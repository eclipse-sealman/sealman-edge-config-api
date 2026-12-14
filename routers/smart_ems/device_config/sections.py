"""The device configuration sections which are saved as desired state and applied together.

A section converts between the API payload (the existing request models), a normalized dict which is stored in
the DB and compared, and SEMS. Reading and writing SEMS reuses the existing SEMS routes, so a section is
written exactly like before the desired/current state existed."""
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Dict, Sequence

from routers.smart_ems.config_validation import (
    lan_networks_from_config, validate_interfaces_available, validate_lan_interface, validate_nat_config,
    validate_port_forwarding_rules,
)
from exceptions import UnmatchedDependency
from routers.smart_ems.interfaces import ALL_LAN_INTERFACES
from routers.smart_ems.routes.get_smart_ems_config_cellular import get_smart_ems_config_cellular
from routers.smart_ems.routes.get_smart_ems_config_nat import get_smart_ems_config_nat
from routers.smart_ems.routes.get_smart_ems_config_ntp import get_smart_ems_config_ntp, ntp_defaults
from routers.smart_ems.routes.get_smart_ems_config_portforwarding import get_smart_ems_config_portforwarding
from routers.smart_ems.routes.get_smart_ems_lan import get_smart_ems_lan
from routers.smart_ems.routes.post_smart_ems_config_nat import post_smart_ems_config_nat
from routers.smart_ems.routes.post_smart_ems_config_ntp import post_smart_ems_config_ntp
from routers.smart_ems.routes.post_smart_ems_config_portforwarding import post_smart_ems_config_portforwarding
from routers.smart_ems.routes.post_smart_ems_update_lan import post_smart_ems_update_lan
from routers.smart_ems.routes.post_smart_ems_config_cellular import post_smart_ems_config_cellular
from routers.smart_ems.schemas import (
    CellularInterface, ConfigCellular, LanInterface, NatConfig, NtpConfig, PortForwardingConfig, SemsUpdateLan,
)

LAN_INTERFACES = ALL_LAN_INTERFACES
# lan1 of the SEMS config template unless it is configured: what a stored LAN config without lan1 stands for
LAN1_DEFAULT = {"dhcp": False, "ip": "192.168.2.1", "subnet": "24"}


class ConfigSection(ABC):
    name: ClassVar[str]
    # path of a list in the section config -> field identifying its rows (see diff.py)
    list_keys: ClassVar[Dict[str, str]] = {}

    @abstractmethod
    def normalize(self, payload: Any) -> Dict[str, Any]:
        """API payload (or the model parsed from SEMS) -> config as it is stored and compared."""

    @abstractmethod
    async def read(self, device: str) -> Dict[str, Any]:
        """The normalized config which is currently set in SEMS."""

    @abstractmethod
    async def write(self, device: str, config: Dict[str, Any]) -> None:
        """Write a normalized config to SEMS. Raises if SEMS doesn't accept it."""

    def validate(self, config: Dict[str, Any], full_config: Dict[str, Any],
                 lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> None:
        """Raise if `config` can't be written. `full_config` holds all sections as they would be after the save,
        `lan_interfaces` are the LAN interfaces of the device."""

    def upgrade(self, config: Dict[str, Any], lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> Dict[str, Any]:
        """A stored config in the current format (stored by an older version, or for interfaces the device doesn't
        have)."""
        return config

    def merge(self, existing: Dict[str, Any], saved: Dict[str, Any]) -> Dict[str, Any]:
        """The desired config after saving `saved` on top of the `existing` desired config."""
        return saved

    def delta(self, target: Dict[str, Any], other: Dict[str, Any]) -> Dict[str, Any]:
        """The part of `target` which has to be written to turn `other` into `target`."""
        return target


class LanSection(ConfigSection):
    name = "lan"

    @staticmethod
    def _normalize_interface(interface: LanInterface) -> Dict[str, Any]:
        if interface.dhcp:
            return {"dhcp": True}
        config: Dict[str, Any] = {"dhcp": False}
        if interface.ip is not None:
            config["ip"] = str(interface.ip)
        if interface.subnet is not None:
            config["subnet"] = interface.subnet
        if interface.gw is not None:
            config["gw"] = str(interface.gw)
        if interface.dns is not None:
            config["dns"] = str(interface.dns)
        return config

    def normalize(self, payload: SemsUpdateLan) -> Dict[str, Any]:
        return {
            name: self._normalize_interface(interface)
            for name in LAN_INTERFACES
            if (interface := getattr(payload, name)) is not None
        }

    async def read(self, device: str) -> Dict[str, Any]:
        interfaces = (await get_smart_ems_lan(device))["interfaceConfig"]
        return self.normalize(SemsUpdateLan(**{
            name: LanInterface.model_validate(interfaces[name]) for name in LAN_INTERFACES if name in interfaces
        }))

    async def write(self, device: str, config: Dict[str, Any]) -> None:
        await post_smart_ems_update_lan(device, SemsUpdateLan.model_validate(config))

    def validate(self, config: Dict[str, Any], full_config: Dict[str, Any],
                 lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> None:
        update = SemsUpdateLan.model_validate(config)
        validate_interfaces_available((name for name in LAN_INTERFACES if getattr(update, name) is not None),
                                      lan_interfaces)
        for name in LAN_INTERFACES:
            interface = getattr(update, name)
            if interface is not None:
                validate_lan_interface(name, interface)

    def upgrade(self, config: Dict[str, Any], lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> Dict[str, Any]:
        upgraded = {name: interface for name, interface in config.items() if name in lan_interfaces}
        if "lan1" in lan_interfaces and "lan1" not in upgraded:
            # lan1 was not configurable before: it always had the template default
            upgraded["lan1"] = dict(LAN1_DEFAULT)
        return upgraded

    def merge(self, existing: Dict[str, Any], saved: Dict[str, Any]) -> Dict[str, Any]:
        # a save may contain only some of the interfaces
        return {**existing, **saved}

    def delta(self, target: Dict[str, Any], other: Dict[str, Any]) -> Dict[str, Any]:
        return {name: interface for name, interface in target.items() if other.get(name) != interface}


class NatSection(ConfigSection):
    name = "nat"
    list_keys = {"nat_rules": "name"}

    def normalize(self, payload: NatConfig) -> Dict[str, Any]:
        # rules of a disabled NAT are not written to SEMS
        rules = payload.model_dump(mode="json")["nat_rules"] if payload.nat_enabled else []
        return {"nat_enabled": payload.nat_enabled, "nat_rules": rules}

    async def read(self, device: str) -> Dict[str, Any]:
        return self.normalize(await get_smart_ems_config_nat(device))

    async def write(self, device: str, config: Dict[str, Any]) -> None:
        await post_smart_ems_config_nat(device, NatConfig.model_validate(config))

    def validate(self, config: Dict[str, Any], full_config: Dict[str, Any],
                 lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> None:
        # same checks as on the SEMS write, which validates against the LAN addresses configured in SEMS
        validate_nat_config(NatConfig.model_validate(config), lan_networks_from_config(full_config.get("lan")),
                            lan_interfaces)

    def upgrade(self, config: Dict[str, Any], lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> Dict[str, Any]:
        # NAT used to map lan2 -> lan3 only
        defaults = {"fromInterface": "lan2", "toInterface": "lan3", "mode": "both"}
        rules = [{**defaults, **rule} if isinstance(rule, dict) else rule for rule in config.get("nat_rules") or []]
        return {**config, "nat_rules": rules} if "nat_rules" in config else config


class PortForwardingSection(ConfigSection):
    name = "port_forwarding"
    list_keys = {"rules": "name"}

    def normalize(self, payload: PortForwardingConfig) -> Dict[str, Any]:
        return {"rules": payload.model_dump(mode="json")["rules"] or []}

    async def read(self, device: str) -> Dict[str, Any]:
        return self.normalize(await get_smart_ems_config_portforwarding(device))

    async def write(self, device: str, config: Dict[str, Any]) -> None:
        await post_smart_ems_config_portforwarding(device, PortForwardingConfig.model_validate(config))

    def validate(self, config: Dict[str, Any], full_config: Dict[str, Any],
                 lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> None:
        validate_port_forwarding_rules(PortForwardingConfig.model_validate(config).get_rules(), lan_interfaces)

    def upgrade(self, config: Dict[str, Any], lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> Dict[str, Any]:
        # port forwarding used to be TCP only
        rules = [{"protocol": "tcp", **rule} if isinstance(rule, dict) else rule for rule in config.get("rules") or []]
        return {**config, "rules": rules} if "rules" in config else config


class CellularSection(ConfigSection):
    name = "cellular"

    def normalize(self, payload: Any) -> Dict[str, Any]:
        if isinstance(payload, ConfigCellular):
            payload = payload.model_dump(mode="json")
        elif isinstance(payload, CellularInterface):
            payload = {"interface": payload.model_dump(mode="json")}
        elif hasattr(payload, "model_dump"):
            payload = payload.model_dump(mode="json")
        else:
            payload = dict(payload)

        interface = CellularInterface.model_validate(payload.get("interface") or {}).model_dump(mode="json")
        interface = {
            key: (value if value is not None else ("off" if key == "state" else ""))
            for key, value in interface.items()
        }
        normalized = {"interface": interface}
        if "cellular" in payload:
            normalized["cellular"] = bool(payload["cellular"])
        return normalized

    async def read(self, device: str) -> Dict[str, Any]:
        try:
            return self.normalize(await get_smart_ems_config_cellular(device))
        except UnmatchedDependency:
            return self.normalize({"cellular": False, "interface": {}})

    async def write(self, device: str, config: Dict[str, Any]) -> None:
        interface = CellularInterface.model_validate(config.get("interface") or {})
        await post_smart_ems_config_cellular(device, interface)

    def validate(self, config: Dict[str, Any], full_config: Dict[str, Any],
                 lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> None:
        CellularInterface.model_validate(config.get("interface") or {})

    def merge(self, existing: Dict[str, Any], saved: Dict[str, Any]) -> Dict[str, Any]:
        return {**existing, **saved, "interface": {**(existing.get("interface") or {}),
                                                    **(saved.get("interface") or {})}}

    def delta(self, target: Dict[str, Any], other: Dict[str, Any]) -> Dict[str, Any]:
        if target.get("interface") == other.get("interface"):
            return {}
        return {"interface": target.get("interface") or {}}


class NtpSection(ConfigSection):
    name = "ntp"

    def normalize(self, payload: Any) -> Dict[str, Any]:
        payload = NtpConfig.model_validate(payload)
        return {
            "ntp_server": payload.ntp_server,
            # an empty list stands for the default servers of the template
            "fallback_servers": payload.fallback_servers or ntp_defaults()["fallback_servers"],
        }

    async def read(self, device: str) -> Dict[str, Any]:
        return self.normalize(await get_smart_ems_config_ntp(device))

    async def write(self, device: str, config: Dict[str, Any]) -> None:
        await post_smart_ems_config_ntp(device, NtpConfig.model_validate(config))

    def validate(self, config: Dict[str, Any], full_config: Dict[str, Any],
                 lan_interfaces: Sequence[str] = ALL_LAN_INTERFACES) -> None:
        NtpConfig.model_validate(config)


# The order is the order in which the sections are written to SEMS: NAT is validated against the LAN addresses.
SECTIONS: Dict[str, ConfigSection] = {
    section.name: section
    for section in (LanSection(), NatSection(), PortForwardingSection(), CellularSection(), NtpSection())
}
