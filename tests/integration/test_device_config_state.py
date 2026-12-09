"""Desired/applied device configuration: save only stores, activate writes to SEMS, the result of the device
decides about the applied config (success: SEMS read back, failure: rollback)."""
import copy
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from db.models.device import Device
from db.models.device_template import DeviceTemplateVariable
from db.repos.device_config_state import DeviceConfigStateRepository
from exceptions import SEMSError
from routers.smart_ems.device_config import service
from routers.smart_ems.device_config.sections import SECTIONS
from smart_ems import SmartEMS
from tests.integration.test_abac_authorization import _repo

DEVICE = "24004333"
BASE = f"/{DEVICE}/smartems/config"

SEMS_CONFIG = {
    "lan": {"lan2": {"dhcp": True}, "lan3": {"dhcp": False, "ip": "192.168.10.1", "subnet": "24"}},
    "nat": {"nat_enabled": False, "nat_rules": []},
    "port_forwarding": {"rules": []},
}
RULE = {"name": "test", "interface": "lan3", "srcPort": 5900, "destAddr": "192.168.10.8", "destPort": 21}


class FakeSems:
    def __init__(self):
        self.config = copy.deepcopy(SEMS_CONFIG)
        self.writes = []
        self.fail_write_of = None
        self.commands = []
        self.config_update_scheduled = False
        self.checks = 0
        self.last_seen = datetime.now(timezone.utc) - timedelta(minutes=20)
        self.last_seen_fails = False

    def reader(self, name):
        async def read(device):
            return copy.deepcopy(self.config[name])
        return read

    def writer(self, name):
        async def write(device, config):
            if self.fail_write_of == name:
                raise SEMSError("SEMS rejected the configuration", status_code=400)
            self.writes.append((name, copy.deepcopy(config)))
            self.config[name] = {**self.config[name], **config} if name == "lan" else copy.deepcopy(config)
            self.config_update_scheduled = True
        return write

    async def status(self, device):
        return {"configUpdateScheduled": self.config_update_scheduled, "edgeCommandStatus": self.commands}

    async def device(self, device, require_template=True):
        if self.last_seen_fails:
            raise SEMSError("SEMS not reachable", status_code=502)
        return {"seenAt": self.last_seen.isoformat()}

    async def check(self, device, auth_context):
        self.checks += 1
        return {"message": "ok"}

    def device_applied(self, status):
        self.commands = [self.command(status)]
        if status == "success":
            self.config_update_scheduled = False

    @staticmethod
    def command(status, name="update_config"):
        return {"cmdName": name, "status": status, "created": datetime.now(timezone.utc).isoformat(), "updated": ""}


@pytest.fixture
def sems(monkeypatch):
    fake = FakeSems()
    for name, section in SECTIONS.items():
        monkeypatch.setattr(section, "read", fake.reader(name))
        monkeypatch.setattr(section, "write", fake.writer(name))
    monkeypatch.setattr(SmartEMS, "get_firmware_update_status", fake.status)
    monkeypatch.setattr(SmartEMS, "get_device_by_serial", fake.device)
    service._last_seen_cache.clear()
    monkeypatch.setattr(service, "post_device_cmd_smartems_check", fake.check)
    # no throttling between two checks of the same device
    monkeypatch.setattr(service, "RECONCILE_LEASE", timedelta(seconds=-1))
    return fake


@pytest.fixture
async def device(db_session):
    db_session.add(Device(device_id=DEVICE, type_id="default", device_data={}))
    await db_session.commit()


async def state(client):
    response = await client.get(f"{BASE}/state")
    assert response.status_code == 200, response.text
    return response.json()


async def save_rule(client, **overrides):
    response = await client.put(f"{BASE}/desired/port-forwarding", json={"rules": [{**RULE, **overrides}]})
    assert response.status_code == 200, response.text
    return response.json()


async def test_first_load_syncs_the_state_from_sems(client, device, sems):
    body = await state(client)

    assert body["state"] == "up_to_date"
    assert body["has_unapplied_changes"] is False
    assert body["sections"]["lan"]["current"] == SEMS_CONFIG["lan"]
    assert body["sections"]["lan"]["desired"] == SEMS_CONFIG["lan"]
    assert sems.writes == []


async def test_unknown_device_is_not_found(client, sems):
    response = await client.get(f"{BASE}/state")
    assert response.status_code == 404


async def test_save_only_stores_the_desired_config_and_returns_the_changes(client, device, sems):
    body = await save_rule(client)

    assert sems.writes == []
    assert body["saved_section"] == "port_forwarding"
    assert body["state"] == "unapplied_changes"
    assert body["changed_sections"] == ["port_forwarding"]
    section = body["sections"]["port_forwarding"]
    assert section["current"] == {"rules": []}
    assert section["desired"] == {"rules": [RULE]}
    assert [(c["change"], c["row_key"], c["row_index"]) for c in section["changes"]] == [("added", "test", 0)]

    edited = await save_rule(client, srcPort=6000)
    assert [(c["change"], c["field"]) for c in edited["sections"]["port_forwarding"]["changes"]] == [("added", None)]
    assert edited["sections"]["port_forwarding"]["desired"]["rules"][0]["srcPort"] == 6000


async def test_save_rejects_invalid_config_and_keeps_the_desired_config(client, device, sems):
    await save_rule(client)

    response = await client.put(f"{BASE}/desired/port-forwarding", json={"rules": [RULE, {**RULE, "srcPort": 1}]})

    assert response.status_code == 400
    assert (await state(client))["sections"]["port_forwarding"]["desired"] == {"rules": [RULE]}


async def test_nat_save_is_validated_against_the_desired_lan3_address(client, device, sems):
    nat = {"nat_enabled": True, "nat_rules": [{"name": "m1", "extIp": "192.168.178.5", "intIp": "10.9.9.9"}]}
    assert (await client.put(f"{BASE}/desired/nat", json=nat)).status_code == 400

    nat["nat_rules"][0]["intIp"] = "192.168.10.50"
    assert (await client.put(f"{BASE}/desired/nat", json=nat)).status_code == 200


async def test_lan_save_merges_the_interfaces(client, device, sems):
    response = await client.put(f"{BASE}/desired/lan", json={"lan2": {"dhcp": False, "ip": "10.0.0.5", "subnet": "16"}})

    assert response.status_code == 200, response.text
    lan = response.json()["sections"]["lan"]
    assert lan["desired"]["lan2"] == {"dhcp": False, "ip": "10.0.0.5", "subnet": "16"}
    assert lan["desired"]["lan3"] == SEMS_CONFIG["lan"]["lan3"]
    assert {c["path"] for c in lan["changes"]} == {"lan2.dhcp", "lan2.ip", "lan2.subnet"}


async def test_activate_without_changes_is_a_conflict(client, device, sems):
    response = await client.post(f"{BASE}/activate")
    assert response.status_code == 409


async def test_activate_writes_the_changed_sections_and_waits_for_the_device(client, device, sems):
    await save_rule(client)
    await client.put(f"{BASE}/desired/lan", json={"lan2": {"dhcp": False, "ip": "10.0.0.5", "subnet": "16"}})

    response = await client.post(f"{BASE}/activate")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "applying"
    assert body["apply_now_triggered"] is False
    assert body["apply"]["next_poll_at"] is not None
    # only what changed: lan2 of the LAN section, not the unchanged lan3 and not the NAT
    assert [name for name, _ in sems.writes] == ["lan", "port_forwarding"]
    assert sems.writes[0][1] == {"lan2": {"dhcp": False, "ip": "10.0.0.5", "subnet": "16"}}
    # the applied config stays as it is until the device confirms
    assert body["sections"]["port_forwarding"]["current"] == {"rules": []}

    assert (await client.post(f"{BASE}/activate")).status_code == 409


async def test_countdown_is_the_last_contact_of_the_device_plus_its_interval(client, device, sems, db_session):
    db_session.add(DeviceTemplateVariable(variable_name="sems_polling_interval", variable_value="1800"))
    await db_session.commit()
    assert (await state(client))["apply"]["next_poll_at"] is None
    await save_rule(client)
    assert (await state(client))["apply"]["next_poll_at"] is None

    body = (await client.post(f"{BASE}/activate")).json()

    apply = body["apply"]
    assert apply["poll_interval_seconds"] == 1800
    assert datetime.fromisoformat(apply["last_seen_at"]) == sems.last_seen
    assert datetime.fromisoformat(apply["next_poll_at"]) == sems.last_seen + timedelta(seconds=1800)
    # every response keeps the countdown, e.g. a save while applying
    assert (await save_rule(client, srcPort=6000))["apply"]["next_poll_at"] == apply["next_poll_at"]


async def test_poll_interval_defaults_to_the_template_default_without_the_variable(client, device, sems):
    assert (await state(client))["apply"]["poll_interval_seconds"] == 600


async def test_late_device_has_a_countdown_in_the_past(client, device, sems):
    sems.last_seen = datetime.now(timezone.utc) - timedelta(hours=3)
    await save_rule(client)

    apply = (await client.post(f"{BASE}/activate")).json()["apply"]

    assert datetime.fromisoformat(apply["next_poll_at"]) < datetime.now(timezone.utc)


async def test_countdown_is_empty_when_sems_has_no_last_contact(client, device, sems):
    sems.last_seen_fails = True
    await save_rule(client)

    body = (await client.post(f"{BASE}/activate")).json()

    assert body["state"] == "applying"
    assert body["apply"]["last_seen_at"] is None
    assert body["apply"]["next_poll_at"] is None


async def test_device_success_stores_what_sems_holds_as_the_applied_config(client, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")

    sems.commands = [sems.command("pending")]
    assert (await state(client))["state"] == "applying"

    sems.device_applied("success")
    body = await state(client)

    assert body["state"] == "up_to_date"
    assert body["sections"]["port_forwarding"]["current"] == {"rules": [RULE]}
    assert body["apply"]["last_attempt"]["status"] == "success"


async def test_changes_saved_while_applying_are_left_for_the_next_activation(client, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")

    during = await save_rule(client, srcPort=6000)
    assert during["state"] == "applying"
    assert during["apply"]["has_newer_changes"] is True

    sems.device_applied("success")
    body = await state(client)

    assert body["state"] == "unapplied_changes"
    assert body["sections"]["port_forwarding"]["current"]["rules"][0]["srcPort"] == 5900
    assert body["sections"]["port_forwarding"]["desired"]["rules"][0]["srcPort"] == 6000


async def test_device_failure_restores_the_applied_config_and_can_be_retried(client, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")
    sems.writes.clear()

    sems.device_applied("error")
    body = await state(client)

    assert body["state"] == "failed"
    assert body["apply"]["last_attempt"]["phase"] == "device"
    assert body["apply"]["last_attempt"]["rolled_back"] is True
    assert sems.writes == [("port_forwarding", {"rules": []})]
    assert body["sections"]["port_forwarding"]["current"] == {"rules": []}
    assert body["sections"]["port_forwarding"]["desired"] == {"rules": [RULE]}

    sems.writes.clear()
    assert (await client.post(f"{BASE}/activate")).json()["state"] == "applying"
    assert sems.writes == [("port_forwarding", {"rules": [RULE]})]


async def test_error_is_detected_although_sems_already_created_a_retry_command(client, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")
    sems.writes.clear()

    # a device reporting an error makes SEMS send the config again as a new pending command
    sems.commands = [sems.command("pending"), sems.command("error")]
    body = await state(client)

    assert body["state"] == "failed"
    assert body["apply"]["last_attempt"]["command_status"] == "error"
    assert sems.writes == [("port_forwarding", {"rules": []})]


async def test_a_retry_which_succeeds_after_an_error_is_a_success(client, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")

    sems.commands = [sems.command("error"), sems.command("success")]
    sems.config_update_scheduled = False

    assert (await state(client))["state"] == "up_to_date"


async def test_commands_of_other_kinds_are_ignored(client, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")

    sems.commands = [sems.command("error", name="update_firmware"), sems.command("success", name="get_config")]
    sems.config_update_scheduled = False

    assert (await state(client))["state"] == "applying"


async def test_taking_back_the_failed_changes_clears_the_failure(client, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")
    sems.device_applied("critical")
    assert (await state(client))["state"] == "failed"

    response = await client.put(f"{BASE}/desired/port-forwarding", json={"rules": []})

    assert response.json()["state"] == "up_to_date"


async def test_write_failure_activates_nothing_and_undoes_the_partial_write(client, device, sems):
    await save_rule(client)
    await client.put(f"{BASE}/desired/lan", json={"lan2": {"dhcp": False, "ip": "10.0.0.5", "subnet": "16"}})
    sems.fail_write_of = "port_forwarding"

    response = await client.post(f"{BASE}/activate", params={"apply_now": "true"})

    assert response.status_code == 400
    assert sems.checks == 0
    # lan was written before port forwarding failed -> restored
    assert sems.config["lan"] == SEMS_CONFIG["lan"]
    body = await state(client)
    assert body["state"] == "failed"
    assert body["apply"]["last_attempt"]["phase"] == "write"
    assert "SEMS rejected" in body["apply"]["last_attempt"]["error"]
    assert body["sections"]["port_forwarding"]["desired"] == {"rules": [RULE]}


async def test_apply_now_triggers_the_device_only_for_an_activated_config(client, device, sems):
    assert (await client.post(f"{BASE}/apply-now")).status_code == 409

    await save_rule(client)
    activated = await client.post(f"{BASE}/activate", params={"apply_now": "true"})
    assert activated.json()["apply_now_triggered"] is True
    assert sems.checks == 1

    assert (await client.post(f"{BASE}/apply-now")).status_code == 200
    assert sems.checks == 2


async def test_interrupted_activation_is_recovered(client, db_session, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")
    await db_session.execute(text(
        "UPDATE device_config_states SET apply_written_at = NULL, lease_until = now() - interval '1 minute'"))
    await db_session.commit()

    body = await state(client)

    assert body["state"] == "failed"
    assert body["apply"]["last_attempt"]["phase"] == "write"


async def test_background_processor_finishes_activations_nobody_is_watching(client, db_session, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")
    sems.device_applied("success")

    repo = _repo(DeviceConfigStateRepository, db_session)
    for device_id in await repo.list_applying_device_ids(datetime.now(timezone.utc)):
        await service.reconcile(device_id, repo)

    row = await repo.get(DEVICE)
    assert row.apply_status == "idle"
    assert row.current_config["port_forwarding"] == {"rules": [RULE]}
