"""A hub device that exists before create_device is never created again, redeployed or deleted by it."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from exceptions import APIError, IoTBackendAPIError
from routers.devices.routes import create_device as module
from smart_ems import SmartEMS


class FakeHub:
    def __init__(self, exists, appears_before_put=False, auth_type="sas"):
        self.auth_type = auth_type
        self.exists = exists
        self.appears_before_put = appears_before_put
        self.calls = []

    async def get(self, url, responses, headers=None):
        self.calls.append("GET")
        if self.exists:
            responses[url] = MagicMock(
                status_code=200,
                json=lambda: {"authentication": {"type": self.auth_type, "symmetricKey": {"primaryKey": "k"}}},
            )
        else:
            responses[url] = MagicMock(status_code=404, text="not found")

    async def put(self, url, responses, _json=None, headers=None):
        self.calls.append("PUT")
        conflict = self.exists or self.appears_before_put
        self.exists = True
        responses[url] = MagicMock(status_code=409 if conflict else 200, text="conflict")

    async def delete(self, url, responses, headers=None):
        self.calls.append("DELETE")
        responses[url] = MagicMock(status_code=204)


def _mocks(monkeypatch, hub, sems_fails=False):
    template_repo = MagicMock()
    template_repo.get_template_variables = AsyncMock(return_value={})
    functions_repo = MagicMock()
    functions_repo.get_functions = AsyncMock(
        return_value=MagicMock(azure_iot_edge_enabled=False, azure_dps_enabled=False)
    )
    repo = MagicMock()
    repo.device_exists = AsyncMock(return_value=False)
    repo.create_device = AsyncMock(return_value={"device_id": "dev"})
    repo.delete_device = AsyncMock()

    platform_template = AsyncMock(return_value=({"id": 1}, 9))
    if sems_fails:
        platform_template = AsyncMock(side_effect=RuntimeError("sems down"))

    base_deployment = AsyncMock()
    monkeypatch.setattr(module, "missing_required_variables", lambda *a, **k: [])
    monkeypatch.setattr(module, "get_async", hub.get)
    monkeypatch.setattr(module, "put_async", hub.put)
    monkeypatch.setattr(module, "delete_async", hub.delete)
    monkeypatch.setattr(module, "get_iothub_auth_headers", lambda: {})
    monkeypatch.setattr(module, "apply_base_deployment", base_deployment)
    monkeypatch.setattr(module, "populate_cache_from_iot_hub_query", AsyncMock())
    monkeypatch.setattr(SmartEMS, "get_device_by_serial", AsyncMock(return_value=None))
    monkeypatch.setattr(SmartEMS, "get_platform_template", platform_template)
    monkeypatch.setattr(SmartEMS, "create_device", AsyncMock())
    return repo, template_repo, functions_repo, base_deployment


async def _create(repo, template_repo, functions_repo):
    return await module.create_device("dev", {}, repo, template_repo, functions_repo, MagicMock())


async def test_existing_hub_device_is_kept_when_registration_fails(monkeypatch):
    hub = FakeHub(exists=True)
    repo, template_repo, functions_repo, _ = _mocks(monkeypatch, hub, sems_fails=True)

    with pytest.raises(RuntimeError):
        await _create(repo, template_repo, functions_repo)

    assert "DELETE" not in hub.calls
    repo.delete_device.assert_awaited_once_with("dev")


async def test_hub_device_created_by_another_caller_is_kept_when_registration_fails(monkeypatch):
    hub = FakeHub(exists=False, appears_before_put=True)
    repo, template_repo, functions_repo, _ = _mocks(monkeypatch, hub, sems_fails=True)

    with pytest.raises(RuntimeError):
        await _create(repo, template_repo, functions_repo)

    assert "DELETE" not in hub.calls


async def test_new_hub_device_is_deleted_when_registration_fails(monkeypatch):
    hub = FakeHub(exists=False)
    repo, template_repo, functions_repo, _ = _mocks(monkeypatch, hub, sems_fails=True)

    with pytest.raises(RuntimeError):
        await _create(repo, template_repo, functions_repo)

    assert hub.calls[-1] == "DELETE"
    repo.delete_device.assert_awaited_once_with("dev")


async def test_existing_hub_device_is_not_created_again_and_keeps_its_deployment(monkeypatch):
    hub = FakeHub(exists=True)
    repo, template_repo, functions_repo, base_deployment = _mocks(monkeypatch, hub)

    await _create(repo, template_repo, functions_repo)

    assert "PUT" not in hub.calls
    base_deployment.assert_not_awaited()


async def test_cache_refresh_is_skipped_only_on_request(monkeypatch):
    repo, template_repo, functions_repo, _ = _mocks(monkeypatch, FakeHub(exists=True))

    await module.create_device("dev", {}, repo, template_repo, functions_repo, MagicMock(), refresh_cache=False)
    module.populate_cache_from_iot_hub_query.assert_not_awaited()

    await _create(repo, template_repo, functions_repo)
    module.populate_cache_from_iot_hub_query.assert_awaited_once_with(repo)


async def test_existing_hub_device_without_sas_key_is_rejected_before_sems_is_changed(monkeypatch):
    hub = FakeHub(exists=True, auth_type="selfSigned")
    repo, template_repo, functions_repo, _ = _mocks(monkeypatch, hub)

    with pytest.raises(APIError) as exc:
        await _create(repo, template_repo, functions_repo)

    assert exc.value.status_code == 400
    assert str(exc.value) == "Hub device dev has no SAS key; authentication type selfSigned is not supported"
    SmartEMS.get_platform_template.assert_not_awaited()
    SmartEMS.create_device.assert_not_awaited()
    assert "DELETE" not in hub.calls
    repo.delete_device.assert_awaited_once_with("dev")


async def test_tpm_device_does_not_need_a_sas_key_on_the_hub(monkeypatch):
    hub = FakeHub(exists=True, auth_type="selfSigned")
    repo, template_repo, functions_repo, _ = _mocks(monkeypatch, hub)
    monkeypatch.setattr(module, "tpm_available", lambda *a, **k: True)

    body = {"authType": "tpm", "registrationId": "reg-1"}
    await module.create_device("dev", body, repo, template_repo, functions_repo, MagicMock())

    SmartEMS.create_device.assert_awaited_once()


async def test_database_row_is_removed_when_the_registration_is_cancelled(monkeypatch):
    hub = FakeHub(exists=True)
    repo, template_repo, functions_repo, _ = _mocks(monkeypatch, hub)
    monkeypatch.setattr(SmartEMS, "get_platform_template", AsyncMock(side_effect=asyncio.CancelledError()))

    with pytest.raises(asyncio.CancelledError):
        await _create(repo, template_repo, functions_repo)

    repo.delete_device.assert_awaited_once_with("dev")
    assert "DELETE" not in hub.calls


async def test_missing_hub_device_is_not_created_when_the_caller_requires_it(monkeypatch):
    hub = FakeHub(exists=False)
    repo, template_repo, functions_repo, _ = _mocks(monkeypatch, hub)
    with pytest.raises(IoTBackendAPIError) as exc:
        await module.create_device("dev", {}, repo, template_repo, functions_repo, MagicMock(), require_hub_device=True)
    assert exc.value.status_code == 404
    assert hub.calls == ["GET"]
    repo.delete_device.assert_awaited_once_with("dev")
