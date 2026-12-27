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
