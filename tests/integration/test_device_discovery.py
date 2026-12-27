"""Device discovery: repository, platform routes, scan and lock."""
import pytest
from sqlalchemy import text

from db.registry import repo_registry
from db.repos.device_discovery import DeviceDiscoveryRepository, DeviceDiscoverySettings
from tests.integration.test_abac_authorization import AbacFixtures


def _repo(session) -> DeviceDiscoveryRepository:
    return repo_registry.get(DeviceDiscoveryRepository)(session)


class TestRepository:
    async def test_there_is_one_settings_row_and_a_save_replaces_it(self, db_session):
        repo = _repo(db_session)
        assert await repo.get_settings() == DeviceDiscoverySettings()
        await repo.save_settings(DeviceDiscoverySettings(enabled=True, tag_filter_name="site", tag_filter_value="a"))
        saved = DeviceDiscoverySettings(metadata_map=[{"field": "city", "tag": "city", "default": None}], attempt_limit=3)
        assert await repo.save_settings(saved) == saved
        assert await repo.get_settings() == saved

    async def test_sync_records_the_hub_devices_that_sealman_does_not_have(self, db_session):
        await AbacFixtures(db_session).setup(devices={"1001": {}})
        repo = _repo(db_session)
        await repo.sync_discovered(["1001", "1002"])
        await repo.sync_discovered(["1001", "1002"])
        assert await repo.list_pending(attempt_limit=5, limit=10) == ["1002"]

    async def test_sync_deletes_the_rows_of_devices_that_left_the_hub_or_are_registered(self, db_session):
        repo = _repo(db_session)
        await repo.sync_discovered(["1002", "1003", "1004"])
        await AbacFixtures(db_session).setup(devices={"1003": {}})
        await repo.sync_discovered(["1003", "1004"])
        assert await repo.list_pending(attempt_limit=5, limit=10) == ["1004"]

    async def test_a_failure_is_counted_and_the_device_stops_at_the_attempt_limit(self, db_session):
        repo = _repo(db_session)
        await repo.sync_discovered(["1002"])
        await repo.mark_failed("1002", "sems", 502, "sems down")
        assert await repo.list_pending(attempt_limit=2, limit=10) == ["1002"]
        await repo.mark_failed("1002", "hub", None, "timeout")
        assert await repo.list_pending(attempt_limit=2, limit=10) == []
        await repo.sync_discovered(["1002"])
        [row] = await repo.list_failed()
        assert (row.device_id, row.attempts, row.failed_step, row.error_code, row.error_text) == (
            "1002", 2, "hub", None, "timeout")
        assert row.last_attempt is not None

    async def test_pending_is_oldest_first_and_limited(self, db_session):
        repo = _repo(db_session)
        await repo.sync_discovered(["1003"])
        await db_session.execute(text("UPDATE discovered_devices SET first_seen = now() - interval '1 hour'"))
        await repo.sync_discovered(["1002", "1003", "1004"])
        assert await repo.list_pending(attempt_limit=5, limit=2) == ["1003", "1002"]

    async def test_retry_puts_a_failed_device_back_in_the_queue(self, db_session):
        repo = _repo(db_session)
        await repo.sync_discovered(["1002"])
        await repo.mark_failed("1002", "sems", 502, "sems down")
        assert await repo.retry("1002") is True
        assert await repo.list_failed() == []
        assert await repo.list_pending(attempt_limit=1, limit=10) == ["1002"]
        assert await repo.retry("9999") is False


URL = "/platform/device-discovery"
DEFAULTS = {"enabled": False, "tag_filter_name": None, "tag_filter_value": None, "metadata_map": [],
            "device_type_id": "default", "attempt_limit": 5}
# The `default` device type requires these four fields and gives them no default.
VALID = {"enabled": True, "tag_filter_name": "site", "tag_filter_value": "plant-1",
         "metadata_map": [{"field": "description", "tag": None, "default": "Discovered device"},
                          {"field": "countryCode", "tag": None, "default": "XX"},
                          {"field": "city", "tag": "city", "default": None},
                          {"field": "geoLocation", "tag": "geoLocation", "default": None}],
         "device_type_id": "default", "attempt_limit": 3}


class TestRoutes:
    async def test_settings_are_saved(self, client):
        assert (await client.put(URL, json=VALID)).json() == VALID
        assert (await client.get(URL)).json() == VALID

    async def test_required_fields_are_checked_only_when_discovery_is_enabled(self, client):
        assert (await client.put(URL, json=DEFAULTS)).status_code == 200
        response = await client.put(URL, json={**DEFAULTS, "enabled": True})
        assert response.status_code == 400
        assert ("Device discovery needs a metadata map entry for the required fields: "
                "city, countryCode, description, geoLocation") in response.json()["message"]

    @pytest.mark.parametrize("change", [
        {"tag_filter_name": "1site"},
        {"tag_filter_name": "site-a"},
        {"tag_filter_value": "o'brien"},
        {"tag_filter_value": None},
        {"tag_filter_name": None},
        {"metadata_map": [{"field": "city"}]},
        {"metadata_map": [{"tag": "city"}]},
        {"metadata_map": VALID["metadata_map"][:3]},
        {"metadata_map": VALID["metadata_map"] + [{"field": "city", "default": "x"}]},
        {"device_type_id": "no-such-type"},
        {"attempt_limit": 0},
    ])
    async def test_invalid_settings_are_rejected_and_not_saved(self, client, change):
        assert (await client.put(URL, json={**VALID, **change})).status_code == 400
        assert (await client.get(URL)).json() == DEFAULTS

    async def test_failed_devices_lists_only_the_failed_rows(self, client, db_session):
        repo = _repo(db_session)
        await repo.sync_discovered(["1002", "1003"])
        await repo.mark_failed("1002", "hub", None, "timeout")
        [row] = (await client.get(f"{URL}/failed-devices")).json()
        assert set(row) == {"device_id", "attempts", "failed_step", "error_code", "error_text", "first_seen", "last_attempt"}
        assert (row["device_id"], row["attempts"], row["failed_step"], row["error_code"], row["error_text"]) == (
            "1002", 1, "hub", None, "timeout")

    async def test_retry_puts_a_failed_device_back_in_the_queue(self, client, db_session):
        repo = _repo(db_session)
        await repo.sync_discovered(["1002"])
        await repo.mark_failed("1002", "sems", 502, "sems down")
        assert (await client.post(f"{URL}/failed-devices/1002/retry")).status_code == 200
        assert (await client.get(f"{URL}/failed-devices")).json() == []
        assert (await client.post(f"{URL}/failed-devices/9999/retry")).status_code == 404


class TestPermissions:
    @pytest.fixture
    def fake_jwt_user(self):
        return {"oid": "discovery-viewer-oid", "sub": "discovery-viewer-oid",
                "preferred_username": "discovery-viewer@test.com", "name": "Viewer", "roles": []}

    @pytest.mark.parametrize("path", [URL, f"{URL}/failed-devices"])
    async def test_read_routes_need_the_config_read_permission(self, client, path):
        assert (await client.get(path)).status_code == 403

    @pytest.mark.parametrize("method,path", [("put", URL), ("post", f"{URL}/failed-devices/1002/retry")])
    async def test_write_routes_need_more_than_the_config_read_permission(self, client, db_session, method, path):
        await AbacFixtures(db_session).setup(
            users={"viewer": "discovery-viewer-oid"},
            roles={"config-reader": ["platform.config.read"]},
            teams={"t": {"roles": ["config-reader"], "users": ["viewer"]}},
        )
        assert (await client.get(URL)).status_code == 200
        assert (await client.request(method, path, json=VALID)).status_code == 403
