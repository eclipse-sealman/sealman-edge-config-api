"""Device discovery: repository, platform routes, scan and lock."""
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from db.registry import repo_registry
from db.repos.device_discovery import DeviceDiscoveryRepository, DeviceDiscoverySettings
from db.repos.platform_functions import PlatformFunctionSettings, PlatformFunctionsRepository
from exceptions import IoTBackendAPIError, SEMSError
from routers.devices import device_discovery as scan
from smart_ems import SmartEMS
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
        await repo.sync_discovered([])
        assert await repo.list_pending(attempt_limit=5, limit=10) == []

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
        await repo.mark_failed("1003", "sems", 502, "sems down")
        assert await repo.list_pending(attempt_limit=5, limit=2) == ["1002", "1004"]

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
        {"metadata_map": VALID["metadata_map"] + [{"field": "extra"}]},
        {"metadata_map": VALID["metadata_map"] + [{"tag": "city"}]},
        {"metadata_map": VALID["metadata_map"] + [{"field": "city", "default": "x"}]},
        {"device_type_id": "no-such-type"},
        {"attempt_limit": 0},
        {"attempt_limit": 101},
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


def _fakes(monkeypatch, hub, create=None):
    query, create = AsyncMock(return_value=hub), create or AsyncMock()
    monkeypatch.setattr(scan, "query_hub_edge_devices", query)
    monkeypatch.setattr(scan, "create_device", create)
    monkeypatch.setattr(scan, "missing_required_variables", lambda *a, **k: [])
    monkeypatch.setattr(SmartEMS, "init_done", classmethod(lambda cls: True))
    return query, create


async def _enable(session, **settings):
    await _repo(session).save_settings(DeviceDiscoverySettings(enabled=True, **settings))


class TestScan:
    @pytest.mark.parametrize("blocker", ["switch off", "azure iot edge off", "platform not configured", "no sems login"])
    async def test_scan_does_nothing_when_it_is_off_or_the_platform_is_not_ready(self, db_session, monkeypatch, blocker):
        await _repo(db_session).save_settings(DeviceDiscoverySettings(enabled=blocker != "switch off"))
        functions = repo_registry.get(PlatformFunctionsRepository)(db_session)
        await functions.save_functions(PlatformFunctionSettings(azure_iot_edge_enabled=blocker != "azure iot edge off"))
        query, create = _fakes(monkeypatch, {"1002": {}})
        if blocker == "platform not configured":
            monkeypatch.setattr(scan, "missing_required_variables", lambda *a, **k: ["sems_url"])
        if blocker == "no sems login":
            monkeypatch.setattr(SmartEMS, "init_done", classmethod(lambda cls: False))
        assert await scan.run_discovery_scan(db_session) == 0
        query.assert_not_awaited()
        create.assert_not_awaited()

    async def test_scan_registers_a_new_hub_device_with_metadata_from_its_tags(self, db_session, monkeypatch):
        await _enable(db_session, metadata_map=[{"field": "city", "tag": "city", "default": None}])
        await AbacFixtures(db_session).setup(devices={"1001": {}})
        _, create = _fakes(monkeypatch, {"1001": {}, "1002": {"city": "Lyon"}})
        assert await scan.run_discovery_scan(db_session) == 1
        assert create.await_args.args[:2] == ("1002", {"authType": "sas", "meta": {"city": "Lyon"}, "type_id": "default"})
        assert create.await_args.kwargs == {"refresh_cache": False, "require_hub_device": True}
        assert await _repo(db_session).list_pending(attempt_limit=5, limit=10) == []

    async def test_scan_registers_at_most_the_batch_size(self, db_session, monkeypatch):
        monkeypatch.setattr(scan, "DEVICE_DISCOVERY_BATCH_SIZE", 2)
        await _enable(db_session)
        _, create = _fakes(monkeypatch, {"1002": {}, "1003": {}, "1004": {}})
        assert await scan.run_discovery_scan(db_session) == 2
        assert [call.args[0] for call in create.await_args_list] == ["1002", "1003"]
        assert await _repo(db_session).list_pending(attempt_limit=5, limit=10) == ["1004"]

    async def test_a_failed_registration_is_recorded_and_the_scan_continues(self, db_session, monkeypatch):
        async def create(device_id, *args, **kwargs):
            if device_id == "1002":
                raise SEMSError("sems down", 502)

        await _enable(db_session)
        _fakes(monkeypatch, {"1002": {}, "1003": {}}, AsyncMock(side_effect=create))
        assert await scan.run_discovery_scan(db_session) == 1
        [row] = await _repo(db_session).list_failed()
        assert (row.device_id, row.attempts, row.failed_step, row.error_code, row.error_text) == (
            "1002", 1, "sems", 502, "sems down")
        assert await _repo(db_session).list_pending(attempt_limit=5, limit=10) == ["1002"]

    async def test_database_failure_is_recorded_and_the_session_stays_usable(self, db_session, monkeypatch):
        async def create(device_id, *args, **kwargs):
            if device_id == "1002":
                await db_session.execute(text("SELECT 1 / 0"))  # PostgreSQL aborts the transaction

        await _enable(db_session)
        _fakes(monkeypatch, {"1002": {}, "1003": {}}, AsyncMock(side_effect=create))
        assert await scan.run_discovery_scan(db_session) == 1
        [row] = await _repo(db_session).list_failed()
        assert (row.device_id, row.failed_step, row.error_code) == ("1002", "database", None)
        assert "division by zero" in row.error_text
        assert "SELECT" not in row.error_text

    async def test_a_device_at_the_attempt_limit_waits_for_a_retry(self, db_session, monkeypatch):
        await _enable(db_session, attempt_limit=1)
        _, create = _fakes(monkeypatch, {"1002": {}}, AsyncMock(side_effect=RuntimeError("boom")))
        await scan.run_discovery_scan(db_session)
        await scan.run_discovery_scan(db_session)
        assert create.await_count == 1
        assert await _repo(db_session).retry("1002") is True
        await scan.run_discovery_scan(db_session)
        assert create.await_count == 2

    async def test_a_connection_error_stops_the_scan_and_counts_no_attempt(self, db_session, monkeypatch):
        await _enable(db_session)
        _, create = _fakes(monkeypatch, {"1002": {}, "1003": {}}, AsyncMock(side_effect=httpx.ConnectError("no route")))
        with pytest.raises(httpx.ConnectError):
            await scan.run_discovery_scan(db_session)
        assert create.await_count == 1
        assert await _repo(db_session).list_failed() == []
        assert await _repo(db_session).list_pending(attempt_limit=5, limit=10) == ["1002", "1003"]

    async def test_a_read_timeout_counts_as_an_attempt_and_the_scan_continues(self, db_session, monkeypatch):
        async def create(device_id, *args, **kwargs):
            if device_id == "1002":
                raise httpx.ReadTimeout("")

        await _enable(db_session)
        _fakes(monkeypatch, {"1002": {}, "1003": {}}, AsyncMock(side_effect=create))
        assert await scan.run_discovery_scan(db_session) == 1
        [row] = await _repo(db_session).list_failed()
        assert (row.device_id, row.attempts, row.failed_step, row.error_text) == ("1002", 1, "unknown", "ReadTimeout: ")

    async def test_a_device_that_fails_the_required_field_check_is_recorded_and_leaves_no_row(self, db_session, monkeypatch):
        # The real create_device runs on the scan session. The `default` type requires fields that the empty map does not give.
        import routers.devices.routes.create_device as create_module

        await _enable(db_session)
        monkeypatch.setattr(scan, "query_hub_edge_devices", AsyncMock(return_value={"1002": {}}))
        monkeypatch.setattr(scan, "missing_required_variables", lambda *a, **k: [])
        monkeypatch.setattr(create_module, "missing_required_variables", lambda *a, **k: [])
        monkeypatch.setattr(SmartEMS, "init_done", classmethod(lambda cls: True))
        monkeypatch.setattr(SmartEMS, "get_device_by_serial", AsyncMock(return_value=None))
        assert await scan.run_discovery_scan(db_session) == 0
        [row] = await _repo(db_session).list_failed()
        assert (row.device_id, row.attempts, row.failed_step, row.error_code) == ("1002", 1, "check", 422)
        assert (await db_session.execute(text("SELECT count(*) FROM devices WHERE device_id = '1002'"))).scalar() == 0

    async def test_hub_query_failure_changes_nothing(self, db_session, monkeypatch):
        await _enable(db_session)
        await _repo(db_session).sync_discovered(["1002"])
        query, create = _fakes(monkeypatch, {})
        query.side_effect = IoTBackendAPIError("hub", 503)
        with pytest.raises(IoTBackendAPIError):
            await scan.run_discovery_scan(db_session)
        assert await _repo(db_session).list_pending(attempt_limit=5, limit=10) == ["1002"]
        create.assert_not_awaited()


async def test_scan_is_skipped_while_another_process_holds_the_lock(postgres_container, monkeypatch):
    engine = create_async_engine(postgres_container, poolclass=NullPool)
    run = AsyncMock()
    monkeypatch.setattr(scan, "AsyncSessionLocal", async_sessionmaker(bind=engine, expire_on_commit=False))
    monkeypatch.setattr(scan, "run_discovery_scan", run)
    try:
        async with engine.connect() as other_process:
            await other_process.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(scan.DISCOVERY_LOCK_KEY, 0))))
            await scan.run_device_discovery()
            run.assert_not_awaited()
        await scan.run_device_discovery()
        run.assert_awaited_once()
    finally:
        await engine.dispose()
