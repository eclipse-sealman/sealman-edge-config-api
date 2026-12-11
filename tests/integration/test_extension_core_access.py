"""Extensions call core routes on the internal app with their X-Internal-Key."""
import pytest
from sqlalchemy import select

import constants

from db.models.device import Device
from tests.integration.test_abac_authorization import AbacFixtures
from tests.integration.test_extensions_management_routes import _sample_registration, _unique_name

BOTH = ["device.read", "device.endpoint.read"]
WITH_DATA = "/core/devices/with-data?device_field=core_key"


def _manifest(name: str, core_permissions: list) -> dict:
    return {**_sample_registration(name), "core_permissions": core_permissions}


async def test_manifest_refuses_a_permission_that_the_setting_does_not_permit(client, monkeypatch):
    response = await client.post("/extensions", json=_manifest(_unique_name("perm"), ["device.delete"]))
    assert response.status_code == 422
    assert "EXTENSIONS_GRANTABLE_PERMISSIONS" in response.text
    # only core permissions, also when the setting permits everything
    monkeypatch.setattr(constants, "EXTENSIONS_GRANTABLE_PERMISSIONS", "*")
    assert (await client.post("/extensions", json=_manifest(_unique_name("perm"), ["device.delete"]))).status_code == 201
    assert (await client.post("/extensions", json=_manifest(_unique_name("perm"), ["other.read"]))).status_code == 422


async def test_grantable_permissions_are_listed_for_the_form(client, monkeypatch):
    monkeypatch.setattr(constants, "EXTENSIONS_GRANTABLE_PERMISSIONS", "device.endpoint.*")
    response = await client.get("/extensions/core-permissions")
    assert response.status_code == 200
    assert sorted(p["name"] for p in response.json()) == ["device.endpoint.read", "device.endpoint.write"]
    assert all(p["description"] for p in response.json())


async def test_replace_changes_the_stored_permissions(client):
    name = _unique_name("perm")
    created = await client.post("/extensions", json=_manifest(name, ["device.read", "device.endpoint.read"]))
    assert created.status_code == 201
    assert created.json()["core_permissions"] == ["device.read", "device.endpoint.read"]
    assert (await client.put(f"/extensions/{name}", json=_manifest(name, ["device.read"]))).status_code == 200
    assert (await client.get(f"/extensions/{name}")).json()["core_permissions"] == ["device.read"]


async def test_replace_without_the_field_keeps_the_stored_permissions(client):
    """A client that does not know the field (the app's edit page) must not remove the permissions."""
    name = _unique_name("perm")
    assert (await client.post("/extensions", json=_manifest(name, BOTH))).status_code == 201
    assert (await client.put(f"/extensions/{name}", json=_sample_registration(name))).status_code == 200
    assert (await client.get(f"/extensions/{name}")).json()["core_permissions"] == BOTH
    assert (await client.put(f"/extensions/{name}", json=_manifest(name, []))).status_code == 200
    assert (await client.get(f"/extensions/{name}")).json()["core_permissions"] == []


@pytest.fixture
async def device(db_session):
    await AbacFixtures(db_session).setup(devices={"core-key-device": {"core_key": "x"}})


async def _enabled(client, core_permissions: list) -> tuple:
    """Registers and enables an extension; returns its name and its internal key."""
    name = _unique_name("core_access")
    created = await client.post("/extensions", json=_manifest(name, core_permissions))
    assert created.status_code == 201
    assert (await client.post(f"/extensions/{name}/enable")).status_code == 200
    return name, created.json()["internal_key"]


async def test_extension_reads_devices_until_a_permission_is_removed(client, internal_client, device):
    name, key = await _enabled(client, BOTH)
    headers = {"X-Internal-Key": key}
    response = await internal_client.get(WITH_DATA, headers=headers)
    assert response.status_code == 200
    assert [item["device_id"] for item in response.json()["items"]] == ["core-key-device"]
    # a router other than `devices`: all routers are mounted
    assert (await internal_client.get("/core/device-types", headers=headers)).status_code == 200

    assert (await client.put(f"/extensions/{name}", json=_manifest(name, ["device.read"]))).status_code == 200
    assert (await internal_client.get(WITH_DATA, headers=headers)).status_code == 403


async def test_a_narrower_setting_takes_effect_without_a_new_manifest(client, internal_client, device, monkeypatch):
    name, key = await _enabled(client, BOTH)
    headers = {"X-Internal-Key": key}
    assert (await internal_client.get(WITH_DATA, headers=headers)).status_code == 200
    monkeypatch.setattr(constants, "EXTENSIONS_GRANTABLE_PERMISSIONS", "device.read")
    assert (await internal_client.get(WITH_DATA, headers=headers)).status_code == 403
    assert (await client.put(f"/extensions/{name}", json=_manifest(name, BOTH))).status_code == 422


async def test_bad_key_or_disabled_extension_is_refused(client, internal_client):
    name, key = await _enabled(client, BOTH)
    assert (await internal_client.get(WITH_DATA, headers={"Authorization": "Bearer user-token"})).status_code == 401
    assert (await internal_client.get(WITH_DATA, headers={"X-Internal-Key": "unknown"})).status_code == 401
    assert (await client.post(f"/extensions/{name}/disable")).status_code == 200
    assert (await internal_client.get(WITH_DATA, headers={"X-Internal-Key": key})).status_code == 401


async def test_key_cannot_write(client, internal_client, device, db_session):
    _, key = await _enabled(client, BOTH)
    response = await internal_client.delete("/core/devices/core-key-device", headers={"X-Internal-Key": key})
    assert response.status_code == 403
    found = await db_session.execute(select(Device).where(Device.device_id == "core-key-device"))
    assert found.scalar_one_or_none() is not None


async def test_management_api_is_not_on_the_internal_app(client, internal_client):
    _, key = await _enabled(client, BOTH)
    for path in ("/core/extensions", "/extensions"):
        assert (await internal_client.get(path, headers={"X-Internal-Key": key})).status_code == 404


async def test_key_is_not_a_login_on_the_public_app(client):
    from auth import validate_jwt
    from main import app

    _, key = await _enabled(client, BOTH)
    app.dependency_overrides.pop(validate_jwt)  # the real token check; the fixture clears the rest
    public_path = WITH_DATA.removeprefix("/core")
    assert (await client.get(public_path, headers={"X-Internal-Key": key})).status_code == 401


async def test_internal_route_under_the_core_prefix_is_refused(client):
    manifest = _manifest(_unique_name("shadow"), [])
    manifest["routes"][0].update(path="/core/shadow", visibility="internal")
    assert (await client.post("/extensions", json=manifest)).status_code == 422
