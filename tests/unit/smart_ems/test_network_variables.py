import json

from constants import NAT_RULES_VARIABLE, PORT_FORWARDS_VARIABLE
from routers.smart_ems.network_variables import (
    migrate_legacy_variables, read_nat_rules, read_port_forwarding_rules,
)

LEGACY_NAT = {
    "nat_enabled": "true",
    "nat_machine_1": "machine1",
    "nat_machine_1_lan2": "192.168.178.201",
    "nat_machine_1_lan3": "172.22.220.100",
    "nat_machine_2": "machine2",
    "nat_machine_2_lan2": "192.168.178.202",
    "nat_machine_2_lan3": "172.22.220.101",
}
LEGACY_PFWD = {
    "pfwd_name_1": "web",
    "pfwd_value_1": "iifname lan2 tcp dport 8080 dnat to 192.168.1.5:80",
    "pfwd_name_2": "ssh",
    "pfwd_value_2": "iifname lan1 tcp dport 2222 dnat to 192.168.1.6:22",
}


def test_migrates_the_former_nat_variables():
    variables = {**LEGACY_NAT, "other": "kept"}

    changed, problems = migrate_legacy_variables(variables)

    assert changed and problems == []
    assert set(variables) == {"other", NAT_RULES_VARIABLE}
    assert json.loads(variables[NAT_RULES_VARIABLE]) == {
        "machine1": {"from": "lan2", "to": "lan3", "external_ip": "192.168.178.201",
                     "internal_ip": "172.22.220.100", "mode": "both"},
        "machine2": {"from": "lan2", "to": "lan3", "external_ip": "192.168.178.202",
                     "internal_ip": "172.22.220.101", "mode": "both"},
    }


def test_migrates_the_former_port_forwarding_variables():
    variables = {**LEGACY_PFWD, "other": "kept"}

    changed, problems = migrate_legacy_variables(variables)

    assert changed and problems == []
    assert set(variables) == {"other", PORT_FORWARDS_VARIABLE}
    assert json.loads(variables[PORT_FORWARDS_VARIABLE]) == {
        "web": {"from": "lan2", "protocol": "tcp", "src_port": 8080, "dest_addr": "192.168.1.5", "dest_port": 80},
        "ssh": {"from": "lan1", "protocol": "tcp", "src_port": 2222, "dest_addr": "192.168.1.6", "dest_port": 22},
    }


def test_migrated_variables_read_the_same_rules():
    variables = {**LEGACY_NAT, **LEGACY_PFWD}
    nat_before = read_nat_rules(variables)
    port_forwarding_before = read_port_forwarding_rules(variables)

    migrate_legacy_variables(variables)

    assert read_nat_rules(variables) == nat_before
    assert read_port_forwarding_rules(variables) == port_forwarding_before


def test_disabled_nat_leaves_nothing_behind():
    variables = {"nat_machine_1": "machine1", "nat_machine_1_lan2": "192.168.178.201",
                 "nat_machine_1_lan3": "172.22.220.100"}

    changed, problems = migrate_legacy_variables(variables)

    assert changed and problems == []
    assert variables == {}


def test_names_used_twice_are_made_unique():
    variables = {**LEGACY_NAT, "nat_machine_2": "machine1"}

    migrate_legacy_variables(variables)

    assert list(json.loads(variables[NAT_RULES_VARIABLE])) == ["machine1", "machine1_2"]


def test_new_variables_win_over_the_former_ones():
    variables = {**LEGACY_NAT, NAT_RULES_VARIABLE: "{}"}

    changed, _ = migrate_legacy_variables(variables)

    assert changed
    assert variables == {NAT_RULES_VARIABLE: "{}"}


def test_rules_which_can_not_be_converted_are_left_untouched():
    variables = {
        "pfwd_name_1": "custom",
        "pfwd_value_1": "iifname lan2 udp dport 53 dnat to 192.168.1.5:53 comment x",
        **{k: v for k, v in LEGACY_NAT.items()},
    }

    changed, problems = migrate_legacy_variables(variables)

    # the NAT variables are migrated, the port forwarding ones stay as they are
    assert changed
    assert problems == ["port forwarding rule 'custom' has an unknown format"]
    assert "pfwd_name_1" in variables and PORT_FORWARDS_VARIABLE not in variables
    assert NAT_RULES_VARIABLE in variables and "nat_machine_1" not in variables


def test_nothing_to_migrate():
    variables = {"ip_lan_2": "10.0.0.1", NAT_RULES_VARIABLE: "{}"}

    assert migrate_legacy_variables(variables) == (False, [])
    assert variables == {"ip_lan_2": "10.0.0.1", NAT_RULES_VARIABLE: "{}"}
