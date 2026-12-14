from helper import DeviceInfo
from smart_ems import SmartEMS
from ..network_variables import read_port_forwarding_rules
from ..schemas import PortForwardingConfig


async def get_smart_ems_config_portforwarding(device: str):
    device_by_serial = await SmartEMS.get_device_by_serial(device)
    device_info = DeviceInfo(device_by_serial)

    device_info.check_eligibility()

    return PortForwardingConfig(rules=read_port_forwarding_rules(device_info.get_device_variables_dict()))
