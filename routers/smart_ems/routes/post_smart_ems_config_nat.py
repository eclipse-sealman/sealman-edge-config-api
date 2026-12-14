from helper import DeviceInfo, TemplateVariables
from smart_ems import SmartEMS, generate_resp_from_device_info
from exceptions import SEMSError
from ..config_validation import lan_networks_from_variables, validate_nat_rules
from ..interfaces import lan_interfaces_for_hardware
from ..network_variables import write_nat_rules
from ..schemas import NatConfig


async def post_smart_ems_config_nat(device: str, config: NatConfig):
    desired_nat_rules = config.get_nat_rules() if config.nat_enabled else []

    device_by_serial = await SmartEMS.get_device_by_serial(device)
    device_info = DeviceInfo(device_by_serial)

    device_info.check_eligibility()
    device_id = device_info.get()["id"]

    device_variables_dict = device_info.get_device_variables_dict()

    validate_nat_rules(desired_nat_rules, lan_networks_from_variables(device_variables_dict),
                       lan_interfaces_for_hardware(device_by_serial.get("hardwareVersion")))
    write_nat_rules(device_variables_dict, desired_nat_rules)

    device_variables = TemplateVariables()
    device_variables.add_from_dict(device_variables_dict)

    body = generate_resp_from_device_info(device_info.get())
    body["variables"] = device_variables.get()
    body["reinstallConfig1"] = True

    if await SmartEMS.edit_device(device_id, body):
        return config
    else:
        raise SEMSError(f"could not update device {device}", status_code=400)
