"""One-time migration of the NAT and port forwarding variables of the devices to the jsonObject variables the SEMS
config template reads now (`nat_rules`, `port_forwards`)."""
import logging

from helper import DeviceInfo, TemplateVariables
from routers.smart_ems.network_variables import migrate_legacy_variables
from smart_ems import SmartEMS, generate_resp_from_device_info, has_platform_template

from .schemas import NetworkVariablesMigrationDevice, NetworkVariablesMigrationResponse

logger = logging.getLogger("EdgeConfigAPI")


async def _migrate_device(serial: str) -> NetworkVariablesMigrationDevice | None:
    """None if the device has nothing to migrate."""
    device_info = await SmartEMS.get_device_by_serial(serial)
    variables = DeviceInfo(device_info).get_device_variables_dict()
    changed, problems = migrate_legacy_variables(variables)
    if changed:
        device_variables = TemplateVariables()
        device_variables.add_from_dict(variables)
        body = generate_resp_from_device_info(device_info)
        body["variables"] = device_variables.get()
        await SmartEMS.edit_device(device_info["id"], body)
    if problems:
        return NetworkVariablesMigrationDevice(device=serial, status="needs_attention", problems=problems)
    return NetworkVariablesMigrationDevice(device=serial, status="migrated") if changed else None


async def migrate_network_variables() -> NetworkVariablesMigrationResponse:
    """Replace the former NAT / port forwarding variables on every device which uses the platform template.

    The devices are not told to apply a new configuration: the rendered config stays the same."""
    devices = [device for device in await SmartEMS.get_device_list() if has_platform_template(device)]
    results = []
    unchanged = 0
    for device in devices:
        serial = str(device.get("serialNumber"))
        try:
            result = await _migrate_device(serial)
        except Exception as ex:
            logger.error(f"Could not migrate the network variables of device {serial}: {ex}")
            result = NetworkVariablesMigrationDevice(device=serial, status="failed", problems=[str(ex)])
        if result is None:
            unchanged += 1
        else:
            results.append(result)

    def count(status: str) -> int:
        return sum(1 for result in results if result.status == status)

    return NetworkVariablesMigrationResponse(
        devices=len(devices),
        migrated=count("migrated"),
        unchanged=unchanged,
        needs_attention=count("needs_attention"),
        failed=count("failed"),
        results=results,
    )
