from helper import DeviceInfo, TemplateVariables
from smart_ems import SmartEMS, generate_resp_from_device_info
from exceptions import SEMSError
from ..schemas import NtpConfig
from .get_smart_ems_config_ntp import FALLBACK_SERVERS_VARIABLE, NTP_SERVER_VARIABLE, ntp_defaults


async def post_smart_ems_config_ntp(device: str, config: NtpConfig):
    device_by_serial = await SmartEMS.get_device_by_serial(device)
    device_info = DeviceInfo(device_by_serial)

    device_info.check_eligibility()
    device_id = device_info.get()["id"]

    defaults = ntp_defaults()
    device_variables_dict = device_info.get_device_variables_dict()
    values = {
        NTP_SERVER_VARIABLE: config.ntp_server,
        # an empty list means the default servers
        FALLBACK_SERVERS_VARIABLE: config.fallback_servers or defaults[FALLBACK_SERVERS_VARIABLE],
    }
    for name, value in values.items():
        if value == defaults[name]:
            # the template renders the default itself
            device_variables_dict.pop(name, None)
        else:
            device_variables_dict[name] = value

    device_variables = TemplateVariables()
    device_variables.add_from_dict(device_variables_dict)

    body = generate_resp_from_device_info(device_info.get())
    body["variables"] = device_variables.get()
    body["reinstallConfig1"] = True

    if await SmartEMS.edit_device(device_id, body):
        return config
    else:
        raise SEMSError(f"could not update device {device}", status_code=400)
