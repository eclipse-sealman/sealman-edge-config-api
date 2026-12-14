"""Validation rules of the device configuration sections.

Shared by the routes which write to SEMS and by the "save desired configuration" routes, so a configuration
which is accepted on save can't be rejected later while it is activated."""
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from helper import is_ip_in_subnet
from exceptions import InvalidInputError, SEMSError
from routers.smart_ems.interfaces import ALL_LAN_INTERFACES
from routers.smart_ems.schemas import LanInterface, NatConfig, NatRule, PortForwardingRule

# static address (ip, subnet) per LAN interface
LanNetworks = Dict[str, Tuple[str, str]]

# address of lan1 in the SEMS config template unless it is configured
LAN1_DEFAULT_NETWORK = ("192.168.2.1", "24")


def validate_lan_interface(if_name: str, interface: LanInterface) -> None:
    if not interface.dhcp and (interface.ip is None or interface.subnet is None):
        raise InvalidInputError(f"for static network configuration of {if_name} at least valid values for "
                                f"ip and subnet ar needed", 400)


def validate_interfaces_available(interfaces: Iterable[str], available: Sequence[str]) -> None:
    for name in interfaces:
        if name not in available:
            raise SEMSError(f"interface {name} is not available on this device "
                            f"(available: {', '.join(available)})", status_code=400)


def lan_networks_from_config(lan_config: Optional[Mapping[str, Any]]) -> LanNetworks:
    """Static addresses of the (normalized) LAN section of a device configuration."""
    lan_config = lan_config or {}
    networks: LanNetworks = {}
    for name in ALL_LAN_INTERFACES:
        interface = lan_config.get(name)
        if interface is None:
            if name == "lan1":
                networks[name] = LAN1_DEFAULT_NETWORK
            continue
        if not interface.get("dhcp") and interface.get("ip") and interface.get("subnet"):
            networks[name] = (str(interface["ip"]), str(interface["subnet"]))
    return networks


def lan_networks_from_variables(variables: Mapping[str, str]) -> LanNetworks:
    """Static addresses configured in the SEMS device variables."""
    networks: LanNetworks = {}
    for index, name in enumerate(ALL_LAN_INTERFACES, start=1):
        if name == "lan1":
            if variables.get("dhcp_lan_1") != "true":
                networks[name] = (variables.get("ip_lan_1", LAN1_DEFAULT_NETWORK[0]),
                                  variables.get("subnet_lan_1", LAN1_DEFAULT_NETWORK[1]))
        elif variables.get(f"ip_lan_{index}") and variables.get(f"subnet_lan_{index}"):
            networks[name] = (variables[f"ip_lan_{index}"], variables[f"subnet_lan_{index}"])
    return networks


def validate_port_forwarding_rules(rules: Sequence[PortForwardingRule],
                                   available: Sequence[str] = ALL_LAN_INTERFACES) -> None:
    validate_interfaces_available((rule.interface for rule in rules), available)

    seen_names = set()
    seen_ports = set()
    for rule in rules:
        if rule.name in seen_names:
            raise SEMSError("duplicate port forwarding rule names are not allowed", status_code=400)
        seen_names.add(rule.name)

        for protocol in ("tcp", "udp") if rule.protocol == "both" else (rule.protocol,):
            key = (rule.interface, rule.srcPort, protocol)
            if key in seen_ports:
                raise SEMSError(
                    f"duplicate port forwarding for interface {rule.interface} and port {rule.srcPort}",
                    status_code=400
                )
            seen_ports.add(key)


def validate_nat_rules(rules: Sequence[NatRule], networks: LanNetworks,
                       available: Sequence[str] = ALL_LAN_INTERFACES) -> None:
    validate_interfaces_available((name for rule in rules for name in (rule.fromInterface, rule.toInterface)),
                                  available)

    seen_names = set()
    seen_ext_ips = set()
    seen_int_ips = set()
    for rule in rules:
        if rule.name in seen_names:
            raise SEMSError("duplicate NAT rule names are not allowed", status_code=400)
        seen_names.add(rule.name)

        if rule.fromInterface == rule.toInterface:
            raise SEMSError("fromInterface and toInterface of a NAT rule must be different", status_code=400)

        to_network = networks.get(rule.toInterface)
        if to_network and not is_ip_in_subnet(rule.intIp, *to_network):
            raise SEMSError(
                f"NAT ip address {rule.intIp} out of range for specified {rule.toInterface} address "
                f"{to_network[0]} and subnet {to_network[1]}", status_code=400)

        from_network = networks.get(rule.fromInterface)
        if from_network and str(rule.extIp) == from_network[0]:
            raise SEMSError(f"NAT external ip {rule.extIp} is the address of {rule.fromInterface} itself",
                            status_code=400)

        if rule.extIp == rule.intIp:
            raise SEMSError("ExtIp and IntIp cannot be the same", status_code=400)

        if rule.extIp in seen_ext_ips or rule.intIp in seen_int_ips:
            raise SEMSError("No repeat extIp or intIp between nat rules allowed", status_code=400)
        seen_ext_ips.add(rule.extIp)
        seen_int_ips.add(rule.intIp)


def validate_nat_config(config: NatConfig, networks: Optional[LanNetworks] = None,
                        available: Sequence[str] = ALL_LAN_INTERFACES) -> None:
    if config.nat_enabled:
        validate_nat_rules(config.get_nat_rules(), networks or {}, available)
