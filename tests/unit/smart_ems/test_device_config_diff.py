from routers.smart_ems.device_config.diff import compute_changes

RULES = {"rules": "name"}


def rule(name, port=5900, dest="192.168.10.8"):
    return {"name": name, "interface": "lan3", "srcPort": port, "destAddr": dest, "destPort": 21}


def test_no_changes():
    config = {"rules": [rule("a")]}
    assert compute_changes(config, {"rules": [rule("a")]}, RULES) == []


def test_modified_field_points_at_the_row_and_field():
    changes = compute_changes({"rules": [rule("a")]}, {"rules": [rule("a", port=6000)]}, RULES)
    assert changes == [{
        "path": "rules.0.srcPort", "change": "modified", "row_index": 0, "row_key": "a", "field": "srcPort",
        "old": 5900, "new": 6000,
    }]


def test_added_and_removed_rows():
    changes = compute_changes({"rules": [rule("a"), rule("b", 6001)]}, {"rules": [rule("a"), rule("c", 6002)]}, RULES)
    assert [(c["change"], c["row_key"], c["row_index"]) for c in changes] == [("added", "c", 1), ("removed", "b", None)]


def test_removing_the_first_row_does_not_mark_the_others_modified():
    changes = compute_changes({"rules": [rule("a"), rule("b", 6001)]}, {"rules": [rule("b", 6001)]}, RULES)
    assert [(c["change"], c["row_key"]) for c in changes] == [("removed", "a")]


def test_rows_without_identity_are_compared_by_index():
    changes = compute_changes({"rules": [rule("a")]}, {"rules": [rule("b")]})
    assert [(c["change"], c["field"], c["row_index"]) for c in changes] == [("modified", "name", 0)]


def test_nested_dicts_and_scalars():
    changes = compute_changes(
        {"lan2": {"dhcp": True}, "lan3": {"dhcp": False, "ip": "10.0.0.1"}},
        {"lan2": {"dhcp": False, "ip": "10.0.1.1"}, "lan3": {"dhcp": False, "ip": "10.0.0.1"}},
    )
    assert {(c["path"], c["change"]) for c in changes} == {("lan2.dhcp", "modified"), ("lan2.ip", "added")}
