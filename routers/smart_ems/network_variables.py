"""NAT and port forwarding rules in the SEMS device variables.

The SEMS config template reads them from the jsonObject variables `nat_rules` and `port_forwards` (see
bootstrap/README.md). Devices which were configured before these variables existed still hold the former variables
(`nat_enabled`, `nat_machine_n[_lan2|_lan3]`, `pfwd_name_n` / `pfwd_value_n`): they are read as a fallback and are
removed when the rules are written."""
import json
import re
from typing import Any, Dict, List, Sequence, Tuple

from pydantic import ValidationError

from constants import NAT_RULES_VARIABLE, PORT_FORWARDS_VARIABLE
from routers.smart_ems.schemas import NatRule, PortForwardingRule

LEGACY_NAT_ENABLED_VARIABLE = "nat_enabled"
_LEGACY_NAT_KEY = re.compile(r"^nat_machine_\d+(_lan\d+)?$")
_LEGACY_PFWD_KEY = re.compile(r"^pfwd_(name|value)_\d+$")
_LEGACY_PFWD_VALUE = re.compile(r"iifname (\w+) tcp dport (\d+) dnat to ([\d\.]+):(\d+)")


def _json_object(value: Any) -> Dict[str, Any]:
    """The object of a jsonObject variable (SEMS hands it out as a JSON string); empty if it holds no object."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def has_legacy_nat_variables(variables: Dict[str, Any]) -> bool:
    return LEGACY_NAT_ENABLED_VARIABLE in variables or any(_LEGACY_NAT_KEY.match(key) for key in variables)


def has_legacy_port_forwarding_variables(variables: Dict[str, Any]) -> bool:
    return any(_LEGACY_PFWD_KEY.match(key) for key in variables)


def _drop_legacy_nat_variables(variables: Dict[str, Any]) -> None:
    for key in [key for key in variables if _LEGACY_NAT_KEY.match(key)]:
        del variables[key]
    variables.pop(LEGACY_NAT_ENABLED_VARIABLE, None)


def _drop_legacy_port_forwarding_variables(variables: Dict[str, Any]) -> None:
    for key in [key for key in variables if _LEGACY_PFWD_KEY.match(key)]:
        del variables[key]


def _legacy_nat_rules(variables: Dict[str, Any]) -> List[Dict[str, Any]]:
    if variables.get(LEGACY_NAT_ENABLED_VARIABLE, "false") != "true":
        return []
    rules = []
    index = 1
    while f"nat_machine_{index}" in variables:
        key = f"nat_machine_{index}"
        rules.append({
            "name": variables.get(key, ""),
            "extIp": variables.get(f"{key}_lan2", ""),
            "intIp": variables.get(f"{key}_lan3", ""),
            "fromInterface": "lan2",
            "toInterface": "lan3",
            "mode": "both",
        })
        index += 1
    return rules


def _legacy_port_forwarding_rules(variables: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """(rules, names of the entries which are not in the format of the config route)."""
    rules, unreadable = [], []
    index = 1
    while f"pfwd_name_{index}" in variables and f"pfwd_value_{index}" in variables:
        name = variables[f"pfwd_name_{index}"]
        match = _LEGACY_PFWD_VALUE.match(variables[f"pfwd_value_{index}"])
        if match:
            rules.append({
                "name": name,
                "interface": match.group(1),
                "protocol": "tcp",
                "srcPort": int(match.group(2)),
                "destAddr": match.group(3),
                "destPort": int(match.group(4)),
            })
        else:
            unreadable.append(name)
        index += 1
    return rules, unreadable


def read_nat_rules(variables: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The NAT rules of a device in the form of `NatRule`."""
    if NAT_RULES_VARIABLE not in variables:
        return _legacy_nat_rules(variables)
    return [
        {
            "name": name,
            "extIp": entry.get("external_ip", ""),
            "intIp": entry.get("internal_ip", ""),
            "fromInterface": entry.get("from", "lan2"),
            "toInterface": entry.get("to", "lan3"),
            "mode": entry.get("mode", "both"),
        }
        for name, entry in _json_object(variables[NAT_RULES_VARIABLE]).items()
        if isinstance(entry, dict)
    ]


def write_nat_rules(variables: Dict[str, Any], rules: Sequence[NatRule]) -> None:
    _drop_legacy_nat_variables(variables)
    if not rules:
        variables.pop(NAT_RULES_VARIABLE, None)
        return
    variables[NAT_RULES_VARIABLE] = json.dumps({
        rule.name: {
            "from": rule.fromInterface,
            "to": rule.toInterface,
            "external_ip": str(rule.extIp),
            "internal_ip": str(rule.intIp),
            "mode": rule.mode,
        }
        for rule in rules
    })


def read_port_forwarding_rules(variables: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The port forwarding rules of a device in the form of `PortForwardingRule`."""
    if PORT_FORWARDS_VARIABLE not in variables:
        return _legacy_port_forwarding_rules(variables)[0]
    return [
        {
            "name": name,
            "interface": entry.get("from", ""),
            "protocol": entry.get("protocol", "tcp"),
            "srcPort": entry.get("src_port"),
            "destAddr": entry.get("dest_addr", ""),
            "destPort": entry.get("dest_port", entry.get("src_port")),
        }
        for name, entry in _json_object(variables[PORT_FORWARDS_VARIABLE]).items()
        if isinstance(entry, dict)
    ]


def write_port_forwarding_rules(variables: Dict[str, Any], rules: Sequence[PortForwardingRule]) -> None:
    _drop_legacy_port_forwarding_variables(variables)
    if not rules:
        variables.pop(PORT_FORWARDS_VARIABLE, None)
        return
    variables[PORT_FORWARDS_VARIABLE] = json.dumps({
        rule.name: {
            "from": rule.interface,
            "protocol": rule.protocol,
            "src_port": rule.srcPort,
            "dest_addr": str(rule.destAddr),
            "dest_port": rule.destPort,
        }
        for rule in rules
    })


def _unique_names(rules: List[Dict[str, Any]]) -> None:
    # the new variables are keyed by the rule name; the former ones allowed a name twice
    seen = set()
    for rule in rules:
        name, number = rule["name"], 1
        while rule["name"] in seen:
            number += 1
            rule["name"] = f"{name}_{number}"
        seen.add(rule["name"])


def migrate_legacy_variables(variables: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Replace the former NAT / port forwarding variables by `nat_rules` / `port_forwards` in place.

    Returns whether `variables` changed and what could not be converted. A kind of rules with such problems is
    left as it is so nothing is lost."""
    changed, problems = False, []

    if has_legacy_nat_variables(variables):
        legacy = _legacy_nat_rules(variables) if NAT_RULES_VARIABLE not in variables else []
        _unique_names(legacy)
        rules, nat_problems = [], []
        for rule in legacy:
            try:
                rules.append(NatRule.model_validate(rule))
            except ValidationError as ex:
                nat_problems.append(f"NAT rule '{rule['name']}': {ex.errors()[0]['msg']}")
        if nat_problems:
            problems.extend(nat_problems)
        else:
            if legacy:
                write_nat_rules(variables, rules)
            else:
                _drop_legacy_nat_variables(variables)
            changed = True

    if has_legacy_port_forwarding_variables(variables):
        legacy, unreadable = (_legacy_port_forwarding_rules(variables)
                              if PORT_FORWARDS_VARIABLE not in variables else ([], []))
        _unique_names(legacy)
        rules, pf_problems = [], [f"port forwarding rule '{name}' has an unknown format" for name in unreadable]
        for rule in legacy:
            try:
                rules.append(PortForwardingRule.model_validate(rule))
            except ValidationError as ex:
                pf_problems.append(f"port forwarding rule '{rule['name']}': {ex.errors()[0]['msg']}")
        if pf_problems:
            problems.extend(pf_problems)
        else:
            if legacy:
                write_port_forwarding_rules(variables, rules)
            else:
                _drop_legacy_port_forwarding_variables(variables)
            changed = True

    return changed, problems
