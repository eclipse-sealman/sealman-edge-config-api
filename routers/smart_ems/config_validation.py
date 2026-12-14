"""Validation rules of the device configuration sections.

Shared by the routes which write to SEMS and by the "save desired configuration" routes, so a configuration
which is accepted on save can't be rejected later while it is activated."""
from typing import List, Sequence

from helper import is_ip_in_subnet
from exceptions import InvalidInputError, SEMSError
from routers.smart_ems.schemas import LanInterface, NatConfig, NatRule, PortForwardingRule

MAX_NAT_RULES = 10
MAX_PORT_FORWARDING_RULES = 10


def validate_lan_interface(if_name: str, interface: LanInterface) -> None:
    if not interface.dhcp and (interface.ip is None or interface.subnet is None):
        raise InvalidInputError(f"for static network configuration of {if_name} at least valid values for "
                                f"ip and subnet ar needed", 400)


def validate_port_forwarding_rules(rules: Sequence[PortForwardingRule]) -> None:
    if len(rules) > MAX_PORT_FORWARDING_RULES:
        raise SEMSError(f"maximum of {MAX_PORT_FORWARDING_RULES} port forwarding rules allowed", status_code=400)

    seen_names = set()
    seen_interface_ports = set()
    for rule in rules:
        if rule.name in seen_names:
            raise SEMSError("duplicate port forwarding rule names are not allowed", status_code=400)
        seen_names.add(rule.name)

        key = f"{rule.interface}:{rule.srcPort}"
        if key in seen_interface_ports:
            raise SEMSError(
                f"duplicate port forwarding for interface {rule.interface} and port {rule.srcPort}",
                status_code=400
            )
        seen_interface_ports.add(key)


def validate_nat_rule_count(rules: Sequence[NatRule]) -> None:
    if len(rules) > MAX_NAT_RULES:
        raise SEMSError(f"maximum of {MAX_NAT_RULES} NAT rules allowed", status_code=400)


def validate_nat_rules(rules: List[NatRule], ip_lan_3: str, subnet_lan_3: str) -> None:
    seen_ext_ips = set()
    seen_int_ips = set()
    for rule in rules:
        if ip_lan_3 and subnet_lan_3:
            if not is_ip_in_subnet(rule.intIp, ip_lan_3, subnet_lan_3):
                raise SEMSError(
                    f"NAT ip address {rule.intIp} out of range for specified LAN address {ip_lan_3} "
                    f"and subnet {subnet_lan_3}", status_code=400)

        if rule.extIp == rule.intIp:
            raise SEMSError("ExtIp and IntIp cannot be the same", status_code=400)

        if rule.extIp in seen_ext_ips or rule.intIp in seen_int_ips:
            raise SEMSError("No repeat extIp or intIp between nat rules allowed", status_code=400)
        seen_ext_ips.add(rule.extIp)
        seen_int_ips.add(rule.intIp)


def validate_nat_config(config: NatConfig, ip_lan_3: str = "", subnet_lan_3: str = "") -> None:
    rules = config.get_nat_rules()
    validate_nat_rule_count(rules)
    if config.nat_enabled:
        validate_nat_rules(rules, ip_lan_3, subnet_lan_3)
