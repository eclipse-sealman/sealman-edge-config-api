"""LAN interfaces of a device. The SEMS config template (`lan_ifaces`) only configures lan1 and lan2 on an EG800."""
from typing import Optional, Tuple

ALL_LAN_INTERFACES: Tuple[str, ...] = ("lan1", "lan2", "lan3")
EG800_HARDWARE_VERSION = "EG800"
EG800_LAN_INTERFACES: Tuple[str, ...] = ("lan1", "lan2")


def lan_interfaces_for_hardware(hardware_version: Optional[str]) -> Tuple[str, ...]:
    """The LAN interfaces of a device with the given SEMS `hardwareVersion` (all of them if unknown)."""
    if hardware_version == EG800_HARDWARE_VERSION:
        return EG800_LAN_INTERFACES
    return ALL_LAN_INTERFACES
