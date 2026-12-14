from pydantic import ValidationError

from bootstrap.template_defaults import read_template_defaults
from helper import DeviceInfo
from smart_ems import SmartEMS
from ..schemas import NtpConfig

NTP_SERVER_VARIABLE = "ntp_server"
FALLBACK_SERVERS_VARIABLE = "fallback_servers"


def ntp_defaults() -> dict:
    """What the SEMS config template renders while the variables are not set."""
    defaults = read_template_defaults()
    return {name: defaults.get(name, "") for name in (NTP_SERVER_VARIABLE, FALLBACK_SERVERS_VARIABLE)}


async def get_smart_ems_config_ntp(device: str) -> NtpConfig:
    device_by_serial = await SmartEMS.get_device_by_serial(device)
    device_info = DeviceInfo(device_by_serial)

    device_info.check_eligibility()

    variables = device_info.get_device_variables_dict()
    defaults = ntp_defaults()
    # the template falls back to the default for an empty value as well
    values = {name: variables.get(name) or defaults[name] for name in defaults}
    try:
        return NtpConfig(**values)
    except ValidationError:
        # a value somebody set directly in SEMS must not make the device unreadable
        return NtpConfig.model_construct(**values)
