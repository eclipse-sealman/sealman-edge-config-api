from helper import DeviceInfo, TemplateVariables
from smart_ems import SmartEMS, generate_resp_from_device_info
from exceptions import SEMSError
from routers.smart_ems.config_validation import validate_interfaces_available, validate_port_forwarding_rules
from routers.smart_ems.interfaces import lan_interfaces_for_hardware
from routers.smart_ems.network_variables import write_port_forwarding_rules
from routers.smart_ems.schemas import PortForwardingConfig


async def post_smart_ems_config_portforwarding(device: str, config: PortForwardingConfig):
    rules = config.get_rules()

    validate_port_forwarding_rules(rules)

    device_by_serial = await SmartEMS.get_device_by_serial(device)
    device_info = DeviceInfo(device_by_serial)

    device_info.check_eligibility()
    device_id = device_info.get()["id"]

    validate_interfaces_available((rule.interface for rule in rules),
                                  lan_interfaces_for_hardware(device_by_serial.get("hardwareVersion")))

    device_variables_dict = device_info.get_device_variables_dict()
    write_port_forwarding_rules(device_variables_dict, rules)

    device_variables = TemplateVariables()
    device_variables.add_from_dict(device_variables_dict)

    body = generate_resp_from_device_info(device_info.get())
    body["variables"] = device_variables.get()
    body["reinstallConfig1"] = True

    if await SmartEMS.edit_device(device_id, body):
        return config
    else:
        raise SEMSError(f"could not update device {device}", status_code=400)
