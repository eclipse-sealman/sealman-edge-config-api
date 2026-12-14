import re
from helper import DeviceInfo, TemplateVariables
from smart_ems import SmartEMS, generate_resp_from_device_info
from exceptions import SEMSError
from ..config_validation import validate_nat_rule_count, validate_nat_rules
from ..schemas import NatConfig


async def post_smart_ems_config_nat(device: str, config: NatConfig):
    desired_nat_rules = config.get_nat_rules()
    validate_nat_rule_count(desired_nat_rules)

    device_by_serial = await SmartEMS.get_device_by_serial(device)
    device_info = DeviceInfo(device_by_serial)

    device_info.check_eligibility()
    device_id = device_info.get()["id"]

    device_variables_dict = device_info.get_device_variables_dict()

    # Collect and remove all keys starting with "nat_machine_" and an integer and optionally "_lan" and an integer
    keys_to_remove = [
        key for key in device_variables_dict if re.match(r"^nat_machine_\d+(_lan\d+)?$", key)]
    for key in keys_to_remove:
        del device_variables_dict[key]

    if not config.nat_enabled:
        # Setting nat_enabled to false doesn't work because of the template. We have to remove it.
        device_variables_dict.pop("nat_enabled", None)
    else:
        device_variables_dict.update({"nat_enabled": "true"})

        ip_lan_3 = device_variables_dict.get("ip_lan_3", "")
        subnet_lan_3 = device_variables_dict.get("subnet_lan_3", "")

        validate_nat_rules(desired_nat_rules, ip_lan_3, subnet_lan_3)

        for i in range(len(desired_nat_rules)):
            ext_ip = desired_nat_rules[i].extIp
            int_ip = desired_nat_rules[i].intIp

            # Construct and assign nat rule
            machine_key = f"nat_machine_{i + 1}"
            lan2_key = f"{machine_key}_lan2"
            lan3_key = f"{machine_key}_lan3"

            nat_rule = {
                machine_key: desired_nat_rules[i].name,
                lan2_key: ext_ip,
                lan3_key: int_ip
            }
            
            device_variables_dict.update(nat_rule)

    device_variables = TemplateVariables()
    device_variables.add_from_dict(device_variables_dict)

    body = generate_resp_from_device_info(device_info.get())
    body["variables"] = device_variables.get()
    body["reinstallConfig1"] = True

    if await SmartEMS.edit_device(device_id, body):
        return config
    else:
        raise SEMSError(f"could not update device {device}", status_code=400)
