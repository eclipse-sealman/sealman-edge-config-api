"""A hub device that exists before create_device is never created again, redeployed or deleted by it."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from routers.devices.routes import create_device as module
from smart_ems import SmartEMS


class FakeHub:
    def __init__(self, exists, appears_before_put=False):
        self.exists = exists
        self.appears_before_put = appears_before_put
        self.calls = []

    async def get(self, url, responses, headers=None):
        self.calls.append("GET")
        if self.exists:
            responses[url] = MagicMock(
                status_code=200, json=lambda: {"authentication": {"symmetricKey": {"primaryKey": "k"}}}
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
