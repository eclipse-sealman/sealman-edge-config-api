"""Extensions call core routes on the internal app with their X-Internal-Key."""
from tests.integration.test_extensions_management_routes import _sample_registration, _unique_name


def _manifest(name: str, core_permissions: list) -> dict:
    return {**_sample_registration(name), "core_permissions": core_permissions}


async def test_manifest_refuses_a_permission_outside_the_list(client):
    response = await client.post("/extensions", json=_manifest(_unique_name("perm"), ["device.delete"]))
    assert response.status_code == 422


async def test_replace_changes_the_stored_permissions(client):
    name = _unique_name("perm")
    created = await client.post("/extensions", json=_manifest(name, ["device.read", "device.endpoint.read"]))
    assert created.status_code == 201
    assert created.json()["core_permissions"] == ["device.read", "device.endpoint.read"]
    assert (await client.put(f"/extensions/{name}", json=_manifest(name, ["device.read"]))).status_code == 200
    assert (await client.get(f"/extensions/{name}")).json()["core_permissions"] == ["device.read"]
