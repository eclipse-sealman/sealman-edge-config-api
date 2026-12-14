from helper import DeviceInfo
from smart_ems import SmartEMS
from ..network_variables import read_nat_rules
from ..schemas import NatConfig


async def get_smart_ems_config_nat(device: str):
    # TODO: Do we want to improve the error handling here?
    device_by_serial = await SmartEMS.get_device_by_serial(device)
    device_info = DeviceInfo(device_by_serial)

    device_info.check_eligibility()

    nat_rules = read_nat_rules(device_info.get_device_variables_dict())

    return NatConfig(nat_enabled=bool(nat_rules), nat_rules=nat_rules)
