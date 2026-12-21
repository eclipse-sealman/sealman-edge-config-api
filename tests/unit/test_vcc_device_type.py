"""New devices become 'Edge gateway with VPN Container Client' while the global sems_edgegatewayvcc switch is on."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from constants import (
    BOOTSTRAP_SEMS_DEVICE_TYPE,
    BOOTSTRAP_SEMS_TEMPLATE_NAME,
    BOOTSTRAP_SEMS_VCC_DEVICE_TYPE,
    EDGE_GATEWAY_VCC_VARIABLE,
)
from exceptions import SEMSError
from helper import templates_of_device_type
from routers.devices.routes import create_device as module
from routers.platform_configuration import service
from smart_ems import SmartEMS
import smart_ems

EG_TYPE_ID = 9
VCC_TYPE_ID = 10


def _template(template_id, device_type_id):
    return {
        "id": template_id,
        "name": BOOTSTRAP_SEMS_TEMPLATE_NAME,
        "deviceType": {"id": device_type_id, "virtualSubnetCidr": 30, "masqueradeType": "disabled"},
    }


TEMPLATES = [_template(1, EG_TYPE_ID), _template(2, VCC_TYPE_ID)]


def test_templates_are_filtered_by_device_type():
    assert templates_of_device_type(TEMPLATES, VCC_TYPE_ID) == [TEMPLATES[1]]
    assert templates_of_device_type(TEMPLATES + [{"id": 3}], EG_TYPE_ID) == [TEMPLATES[0]]


def _post_returning(results, captured=None):
    async def post(url, responses, _json=None, headers=None, timeout=5):
        if captured is not None:
            captured.append(_json)
        responses[url] = MagicMock(status_code=200, json=lambda: {"results": results})

    return post


async def test_template_lookup_by_device_type(monkeypatch):
    monkeypatch.setattr(smart_ems, "post_async", _post_returning(TEMPLATES))

    assert (await SmartEMS.get_template_by_template_name(BOOTSTRAP_SEMS_TEMPLATE_NAME, VCC_TYPE_ID))["id"] == 2
    assert (await SmartEMS.get_template_by_template_name(BOOTSTRAP_SEMS_TEMPLATE_NAME, EG_TYPE_ID))["id"] == 1


async def test_template_lookup_without_device_type_stays_ambiguous(monkeypatch):
    monkeypatch.setattr(smart_ems, "post_async", _post_returning(TEMPLATES))

    with pytest.raises(SEMSError, match="Multiple templates"):
        await SmartEMS.get_template_by_template_name(BOOTSTRAP_SEMS_TEMPLATE_NAME)


async def test_template_lookup_fails_if_device_type_has_no_template(monkeypatch):
    monkeypatch.setattr(smart_ems, "post_async", _post_returning([TEMPLATES[0]]))

    with pytest.raises(SEMSError, match="Could not find template"):
        await SmartEMS.get_template_by_template_name(BOOTSTRAP_SEMS_TEMPLATE_NAME, VCC_TYPE_ID)


async def test_platform_template_resolves_device_type_by_name(monkeypatch):
    async def _paginated(uri, body, rows):
        return [{"id": EG_TYPE_ID, "name": "Edge gateway"}, {"id": VCC_TYPE_ID, "name": BOOTSTRAP_SEMS_VCC_DEVICE_TYPE}]

    monkeypatch.setattr(SmartEMS, "get_paginated_results", _paginated)
    monkeypatch.setattr(smart_ems, "post_async", _post_returning(TEMPLATES))

    template, device_type_id = await SmartEMS.get_platform_template(vcc=True)
    assert (template["id"], device_type_id) == (2, VCC_TYPE_ID)
    template, device_type_id = await SmartEMS.get_platform_template(vcc=False)
    assert (template["id"], device_type_id) == (1, EG_TYPE_ID)


async def test_device_type_bound_variable_is_never_pushed_to_existing_devices(monkeypatch):
    calls = []

    async def _device_ids():
        return [1, 2]

    async def _batch(action, name, ids, extra=None):
        calls.append((action, name))

    monkeypatch.setattr(SmartEMS, "get_platform_template_device_ids", _device_ids)
    monkeypatch.setattr(SmartEMS, "_batch_variable_call", _batch)

    await SmartEMS.apply_variables_to_platform_devices(
        {"sems_device_url": "x", EDGE_GATEWAY_VCC_VARIABLE: "true"}, delete=[EDGE_GATEWAY_VCC_VARIABLE, "sems_certificate"]
    )

    assert calls == [("add", "sems_device_url"), ("delete", "sems_certificate")]


async def test_platform_variable_apply_excludes_device_type_bound_variable(monkeypatch):
    captured = {}

    async def _apply(variables, delete=None):
        captured.update(variables=variables, delete=delete)
        return 1

    monkeypatch.setattr(SmartEMS, "apply_variables_to_platform_devices", _apply)

    await service.apply_platform_variables({EDGE_GATEWAY_VCC_VARIABLE: "true", "sems_device_url": "x"}, True)

    assert EDGE_GATEWAY_VCC_VARIABLE not in captured["variables"]
    assert captured["delete"] == []


def _create_device_mocks(monkeypatch, global_vcc, sems_device=None):
    template_repo = MagicMock()
    template_repo.get_template_variables = AsyncMock(
        return_value={EDGE_GATEWAY_VCC_VARIABLE: global_vcc, "sems_device_url": "sems"}
    )
    functions_repo = MagicMock()
    functions_repo.get_functions = AsyncMock(
        return_value=MagicMock(azure_iot_edge_enabled=False, azure_dps_enabled=False)
    )
    repo = MagicMock()
    repo.device_exists = AsyncMock(return_value=False)
    repo.create_device = AsyncMock(return_value={"device_id": "dev"})

    hub = {"exists": False}

    async def _put(url, responses, _json=None, headers=None):
        hub["exists"] = True
        responses[url] = MagicMock(status_code=201)

    async def _get(url, responses, headers=None):
        responses[url] = MagicMock(
            status_code=200 if hub["exists"] else 404,
            json=lambda: {"authentication": {"symmetricKey": {"primaryKey": "k"}}},
        )

    sems = {}

    async def _platform_template(vcc=False):
        sems["vcc"] = vcc
        return (_template(2, VCC_TYPE_ID), VCC_TYPE_ID) if vcc else (_template(1, EG_TYPE_ID), EG_TYPE_ID)

    async def _create(payload):
        sems["payload"] = payload

    monkeypatch.setattr(module, "missing_required_variables", lambda *a, **k: [])
    monkeypatch.setattr(module, "put_async", _put)
    monkeypatch.setattr(module, "get_async", _get)
    monkeypatch.setattr(module, "get_iothub_auth_headers", lambda: {})
    monkeypatch.setattr(module, "apply_base_deployment", AsyncMock())
    monkeypatch.setattr(module, "populate_cache_from_iot_hub_query", AsyncMock())
    monkeypatch.setattr(SmartEMS, "get_device_by_serial", AsyncMock(return_value=sems_device))
    monkeypatch.setattr(SmartEMS, "get_platform_template", _platform_template)
    monkeypatch.setattr(SmartEMS, "create_device", _create)
    monkeypatch.setattr(SmartEMS, "edit_device", AsyncMock())
    return repo, template_repo, functions_repo, sems


async def _create(monkeypatch, global_vcc, sems_device=None):
    repo, template_repo, functions_repo, sems = _create_device_mocks(monkeypatch, global_vcc, sems_device)
    await module.create_device("dev", {}, repo, template_repo, functions_repo, MagicMock())
    return sems


def _variables(payload):
    return {v["name"]: v["variableValue"] for v in payload["variables"]}


async def test_new_device_becomes_vcc_gateway_when_switch_is_on(monkeypatch):
    sems = await _create(monkeypatch, "true")

    assert sems["vcc"] is True
    assert sems["payload"]["deviceType"] == str(VCC_TYPE_ID)
    assert sems["payload"]["template"] == 2
    assert sems["payload"]["virtualSubnetCidr"] == 30
    assert sems["payload"]["masqueradeType"] == "disabled"
    assert _variables(sems["payload"])[EDGE_GATEWAY_VCC_VARIABLE] == "true"


async def test_vpn_defaults_fall_back_to_the_device_type(monkeypatch):
    monkeypatch.setattr(
        SmartEMS, "get_device_type", AsyncMock(return_value={"virtualSubnetCidr": 29, "masqueradeType": None})
    )

    assert await module._vpn_defaults({"deviceType": {"id": VCC_TYPE_ID}}) == {
        "virtualSubnetCidr": 29,
        "masqueradeType": "disabled",
    }


@pytest.mark.parametrize("global_vcc", ["false", None])
async def test_new_device_stays_plain_gateway_when_switch_is_off(monkeypatch, global_vcc):
    sems = await _create(monkeypatch, global_vcc)

    assert sems["vcc"] is False
    assert sems["payload"]["deviceType"] == str(EG_TYPE_ID)
    assert sems["payload"]["template"] == 1
    assert "virtualSubnetCidr" not in sems["payload"]
    assert _variables(sems["payload"])[EDGE_GATEWAY_VCC_VARIABLE] == "false"


async def test_existing_sems_device_keeps_its_device_type(monkeypatch):
    plain = {"id": 5, "serialNumber": "dev", "deviceType": {"id": EG_TYPE_ID, "name": BOOTSTRAP_SEMS_DEVICE_TYPE}}
    sems = await _create(monkeypatch, "true", sems_device=plain)

    assert sems["vcc"] is False
