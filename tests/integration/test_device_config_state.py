"""Desired/applied device configuration: save only stores, activate writes to SEMS, the result of the device
decides about the applied config (success: SEMS read back, failure: rollback)."""
import copy
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from bootstrap.template_defaults import read_template_defaults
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
DEFAULT_FALLBACK = read_template_defaults()["fallback_servers"]

SEMS_CONFIG = {
    "lan": {
        "lan1": {"dhcp": False, "ip": "192.168.2.1", "subnet": "24"},
        "lan2": {"dhcp": True},
        "lan3": {"dhcp": False, "ip": "192.168.10.1", "subnet": "24"},
    },
    "nat": {"nat_enabled": False, "nat_rules": []},
    "port_forwarding": {"rules": []},
    "cellular": {"cellular": False, "interface": {
        "apn": "", "pin": "", "access_number": "", "auth_method": "",
        "username": "", "password": "", "state": "off",
    }},
    "ntp": {"ntp_server": "", "fallback_servers": DEFAULT_FALLBACK},
}
RULE = {"name": "test", "interface": "lan3", "protocol": "tcp", "srcPort": 5900, "destAddr": "192.168.10.8",
        "destPort": 21}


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
        self.hardware_version = "EG500"

    def reader(self, name):
        async def read(device):
            return copy.deepcopy(self.config[name])
        return read

    def writer(self, name):
        async def write(device, config):
            if self.fail_write_of == name:
                raise SEMSError("SEMS rejected the configuration", status_code=400)
            self.writes.append((name, copy.deepcopy(config)))
            self.config[name] = {**self.config[name], **config} if name in {"lan", "cellular"} else copy.deepcopy(config)
            self.config_update_scheduled = True
        return write

    async def status(self, device):
        return {"configUpdateScheduled": self.config_update_scheduled, "edgeCommandStatus": self.commands}

    async def device(self, device, require_template=True):
        if self.last_seen_fails:
            raise SEMSError("SEMS not reachable", status_code=502)
        return {"seenAt": self.last_seen.isoformat(), "hardwareVersion": self.hardware_version}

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
    service._lan_interfaces_cache.clear()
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


async def test_existing_state_rows_gain_cellular_defaults_without_overwriting_saved_sections(
    client, device, sems, db_session
):
    repo = _repo(DeviceConfigStateRepository, db_session)
    legacy = {
        "lan": {"lan2": {"dhcp": True}},
        "nat": {"nat_enabled": False, "nat_rules": []},
        "port_forwarding": {"rules": []},
    }
    await repo.create(DEVICE, legacy)

    body = await state(client)

    assert body["sections"]["lan"]["desired"] == {**legacy["lan"], "lan1": SEMS_CONFIG["lan"]["lan1"]}
    assert body["sections"]["lan"]["current"] == {**legacy["lan"], "lan1": SEMS_CONFIG["lan"]["lan1"]}
    assert body["sections"]["cellular"]["desired"] == SEMS_CONFIG["cellular"]
    assert body["sections"]["cellular"]["current"] == SEMS_CONFIG["cellular"]
    assert body["sections"]["ntp"]["desired"] == SEMS_CONFIG["ntp"]
    assert body["sections"]["ntp"]["current"] == SEMS_CONFIG["ntp"]
    assert body["changed_sections"] == []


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
    assert body["apply"]["phase"] == "waiting"
    assert body["apply"]["command_status"] is None
    assert body["apply_now_triggered"] is False
    assert body["apply"]["next_poll_at"] is not None
    # only what changed: lan2 of the LAN section, not the unchanged lan3 and not the NAT
    assert [name for name, _ in sems.writes] == ["lan", "port_forwarding"]
    assert sems.writes[0][1] == {"lan2": {"dhcp": False, "ip": "10.0.0.5", "subnet": "16"}}
    # the applied config stays as it is until the device confirms
    assert body["sections"]["port_forwarding"]["current"] == {"rules": []}

    duplicate = await client.post(f"{BASE}/activate")
    assert duplicate.status_code == 200
    assert duplicate.json()["replaced_waiting"] is False
    assert [name for name, _ in sems.writes] == ["lan", "port_forwarding"]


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
    sems.last_seen += timedelta(minutes=10)
    assert (await state(client))["apply"]["next_poll_at"] == apply["next_poll_at"]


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
    assert body["apply"]["phase"] is None
    assert body["apply"]["trigger_requested"] is False
    assert body["sections"]["port_forwarding"]["current"] == {"rules": [RULE]}
    assert body["apply"]["last_attempt"]["status"] == "success"


async def test_changes_saved_while_device_applies_remain_unapplied_after_success(client, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")
    sems.commands = [sems.command("pending")]
    assert (await state(client))["apply"]["phase"] == "applying"

    during = await save_rule(client, srcPort=6000)
    assert during["state"] == "applying"
    assert during["apply"]["phase"] == "applying"
    assert during["apply"]["has_newer_changes"] is True
    assert during["sections"]["port_forwarding"]["current"]["rules"] == []
    assert during["sections"]["port_forwarding"]["desired"]["rules"][0]["srcPort"] == 6000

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
    assert activated.json()["apply"]["trigger_requested"] is True
    assert sems.checks == 1

    assert (await client.post(f"{BASE}/apply-now")).status_code == 200
    assert sems.checks == 1


async def test_waiting_save_is_desired_only_until_activate_replaces_snapshot(client, device, sems, db_session):
    await save_rule(client)
    activated = (await client.post(f"{BASE}/activate", params={"apply_now": "true"})).json()
    initial_deadline = activated["apply"]["next_poll_at"]
    initial_writes = copy.deepcopy(sems.writes)
    repo = _repo(DeviceConfigStateRepository, db_session)
    initial_snapshot = copy.deepcopy((await repo.get(DEVICE)).apply_snapshot)
    assert sems.checks == 1

    saved = await save_rule(client, srcPort=6000)

    assert saved["apply"]["phase"] == "waiting"
    assert saved["apply"]["next_poll_at"] == initial_deadline
    assert saved["apply"]["has_newer_changes"] is True
    assert saved["sections"]["port_forwarding"]["desired"]["rules"][0]["srcPort"] == 6000
    assert sems.writes == initial_writes
    assert sems.config["port_forwarding"]["rules"][0]["srcPort"] == 5900
    assert (await repo.get(DEVICE)).apply_snapshot == initial_snapshot
    assert sems.checks == 1

    acknowledged = await client.post(f"{BASE}/activate", params={"apply_now": "true"})
    assert acknowledged.status_code == 200
    assert acknowledged.json()["replaced_waiting"] is True
    assert acknowledged.json()["apply"]["has_newer_changes"] is False
    assert acknowledged.json()["apply"]["next_poll_at"] == initial_deadline
    assert acknowledged.json()["apply"]["trigger_requested"] is True
    assert acknowledged.json()["apply_now_triggered"] is False
    assert sems.writes[-1] == ("port_forwarding", {"rules": [{**RULE, "srcPort": 6000}]})
    assert (await repo.get(DEVICE)).apply_snapshot["port_forwarding"]["rules"][0]["srcPort"] == 6000
    assert sems.checks == 1


async def test_pending_command_rejects_a_new_activation_and_apply_now(client, device, sems):
    await save_rule(client)
    await client.post(f"{BASE}/activate")
    sems.commands = [sems.command("pending")]

    assert (await client.post(f"{BASE}/activate")).status_code == 409
    applying = await state(client)
    assert applying["apply"]["phase"] == "applying"
    assert applying["apply"]["command_status"] == "pending"

    assert (await client.post(f"{BASE}/apply-now")).status_code == 409


async def test_cellular_without_modem_is_saved_and_activated_through_state_lifecycle(client, device, sems):
    await state(client)
    response = await client.put(
        f"{BASE}/desired/cellular",
        json={"apn": "internet", "pin": "1234", "password": "secret", "state": "on"},
    )

    assert response.status_code == 200, response.text
    section = response.json()["sections"]["cellular"]
    assert section["desired"]["cellular"] is False
    assert set(section["desired"]["interface"]) == {
        "apn", "pin", "access_number", "auth_method", "username", "password", "state",
    }
    assert all(isinstance(value, str) for value in section["desired"]["interface"].values())
    assert section["desired"]["interface"]["apn"] == "internet"
    assert {change["path"] for change in section["changes"]} >= {
        "interface.apn", "interface.pin", "interface.password", "interface.state",
    }
    assert all(
        change["old"] == "<redacted>" or change["new"] == "<redacted>"
        for change in section["changes"]
        if change["field"] in {"pin", "password"}
    )

    activated = await client.post(f"{BASE}/activate")
    assert activated.status_code == 200, activated.text
    assert ("cellular", {"interface": section["desired"]["interface"]}) in sems.writes
    assert activated.json()["apply"]["phase"] == "waiting"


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


async def test_state_names_the_lan_interfaces_of_the_device(client, device, sems):
    assert (await state(client))["lan_interfaces"] == ["lan1", "lan2", "lan3"]


async def test_eg800_has_lan1_and_lan2_only(client, device, sems, db_session):
    sems.hardware_version = "EG800"
    # stored while the device still rendered a lan3
    await _repo(DeviceConfigStateRepository, db_session).create(DEVICE, copy.deepcopy(SEMS_CONFIG))
    sems.config["lan"].pop("lan3")

    body = await state(client)

    assert body["lan_interfaces"] == ["lan1", "lan2"]
    assert set(body["sections"]["lan"]["desired"]) == {"lan1", "lan2"}
    assert set(body["sections"]["lan"]["current"]) == {"lan1", "lan2"}
    assert body["changed_sections"] == []

    rejected = await client.put(f"{BASE}/desired/lan", json={"lan3": {"dhcp": True}})
    assert rejected.status_code == 400
    assert "lan3 is not available" in rejected.text
    nat = {"nat_enabled": True, "nat_rules": [{"name": "m1", "extIp": "192.168.178.5", "intIp": "192.168.10.50"}]}
    assert (await client.put(f"{BASE}/desired/nat", json=nat)).status_code == 400
    assert (await client.put(f"{BASE}/desired/port-forwarding", json={"rules": [RULE]})).status_code == 400
    # lan1 <-> lan2 works
    nat = {"nat_enabled": True, "nat_rules": [{
        "name": "m1", "extIp": "192.168.178.5", "intIp": "192.168.2.50", "fromInterface": "lan2", "toInterface": "lan1",
    }]}
    assert (await client.put(f"{BASE}/desired/nat", json=nat)).status_code == 200


async def test_state_stored_by_an_older_version_is_upgraded_and_not_taken_for_a_change(
    client, device, sems, db_session
):
    legacy = copy.deepcopy(SEMS_CONFIG)
    del legacy["lan"]["lan1"]
    legacy["nat"] = {"nat_enabled": True, "nat_rules": [
        {"name": "m1", "extIp": "192.168.178.5", "intIp": "192.168.10.50"}]}
    legacy["port_forwarding"] = {"rules": [
        {"name": "test", "interface": "lan3", "srcPort": 5900, "destAddr": "192.168.10.8", "destPort": 21}]}
    repo = _repo(DeviceConfigStateRepository, db_session)
    await repo.create(DEVICE, legacy)
    # SEMS holds the same rules (read in the current format)
    upgraded_nat = {"nat_enabled": True, "nat_rules": [{
        "name": "m1", "extIp": "192.168.178.5", "intIp": "192.168.10.50",
        "fromInterface": "lan2", "toInterface": "lan3", "mode": "both"}]}
    sems.config["nat"] = copy.deepcopy(upgraded_nat)
    sems.config["port_forwarding"] = {"rules": [RULE]}

    body = await state(client)

    assert body["changed_sections"] == []
    assert body["sections"]["nat"]["desired"] == upgraded_nat
    assert body["sections"]["port_forwarding"]["desired"] == {"rules": [RULE]}
    assert body["sections"]["lan"]["desired"]["lan1"] == SEMS_CONFIG["lan"]["lan1"]
    row = await repo.get(DEVICE)
    assert row.desired_config["nat"] == upgraded_nat
    assert row.current_config["nat"] == upgraded_nat


async def test_nat_between_lan1_and_lan2_is_validated_against_the_lan1_address(client, device, sems):
    rule = {"name": "m1", "extIp": "192.168.178.5", "intIp": "10.9.9.9", "fromInterface": "lan2", "toInterface": "lan1"}
    assert (await client.put(f"{BASE}/desired/nat", json={"nat_enabled": True, "nat_rules": [rule]})).status_code == 400

    rule["intIp"] = "192.168.2.50"
    response = await client.put(f"{BASE}/desired/nat", json={"nat_enabled": True, "nat_rules": [rule]})

    assert response.status_code == 200, response.text
    assert response.json()["sections"]["nat"]["desired"]["nat_rules"][0]["toInterface"] == "lan1"


async def test_lan1_can_be_configured(client, device, sems):
    response = await client.put(f"{BASE}/desired/lan", json={"lan1": {"dhcp": False, "ip": "10.1.1.1", "subnet": "16"}})

    assert response.status_code == 200, response.text
    lan = response.json()["sections"]["lan"]
    assert lan["desired"]["lan1"] == {"dhcp": False, "ip": "10.1.1.1", "subnet": "16"}
    assert {c["path"] for c in lan["changes"]} == {"lan1.ip", "lan1.subnet"}

    activated = await client.post(f"{BASE}/activate")
    assert activated.status_code == 200, activated.text
    assert sems.writes == [("lan", {"lan1": {"dhcp": False, "ip": "10.1.1.1", "subnet": "16"}})]


async def test_ntp_is_saved_as_desired_and_written_on_activate(client, device, sems):
    response = await client.put(f"{BASE}/desired/ntp", json={"ntp_server": "ntp.example.com", "fallback_servers": ""})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["changed_sections"] == ["ntp"]
    ntp = body["sections"]["ntp"]
    assert ntp["current"] == SEMS_CONFIG["ntp"]
    # an empty fallback list is the default list
    assert ntp["desired"] == {"ntp_server": "ntp.example.com", "fallback_servers": DEFAULT_FALLBACK}
    assert [(c["change"], c["field"]) for c in ntp["changes"]] == [("modified", "ntp_server")]
    assert sems.writes == []

    activated = await client.post(f"{BASE}/activate")

    assert activated.status_code == 200, activated.text
    assert sems.writes == [("ntp", {"ntp_server": "ntp.example.com", "fallback_servers": DEFAULT_FALLBACK})]


async def test_ntp_save_rejects_values_which_can_not_be_rendered(client, device, sems):
    response = await client.put(f"{BASE}/desired/ntp", json={"ntp_server": 'bad"host'})

    assert response.status_code == 400
    assert (await state(client))["sections"]["ntp"]["desired"] == SEMS_CONFIG["ntp"]

