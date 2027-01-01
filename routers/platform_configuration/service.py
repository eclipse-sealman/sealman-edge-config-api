import json
import asyncio
import logging
import re
from typing import Any, Dict, List
from constants import (
    SEMS_URL,
    BOOTSTRAP_SEMS_TEMPLATE_NAME,
    AZURE_IOT_EDGE_ENABLED_VARIABLE,
    CONTAINER_REGISTRY_AUTHS_VARIABLE,
    STATIC_COMPOSE_FILES_VARIABLE,
    MAX_CONTAINER_REGISTRIES,
    CONFIG_TEST_DEVICE_SERIAL,
    CONFIG_TEST_DEVICE_NAME,
    EDGE_GATEWAY_VCC_VARIABLE,
    DEVICE_TYPE_BOUND_VARIABLES,
    SEMS_EDGE_GATEWAY_DEVICE_TYPE_ID,
)
from exceptions import APIError
from smart_ems import SmartEMS, generate_resp_from_device_info, has_platform_template
from async_requests import post_async

logger = logging.getLogger("EdgeConfigAPI")

# Serializes checks so concurrent requests do not race on creating or editing the shared test device.
_config_test_lock = asyncio.Lock()


EDGE_ALLOWED_TYPES = [
    "Edge gateway",
    "Edge gateway with VPN Container Client"
]


def validate_template_variable(name: str, value: str) -> None:
    """Reject malformed JSON for the variables the twig renders verbatim."""
    if name not in (CONTAINER_REGISTRY_AUTHS_VARIABLE, STATIC_COMPOSE_FILES_VARIABLE):
        return
    try:
        parsed = json.loads(value)
    except ValueError:
        raise APIError(f"'{name}' must be a JSON object", 400)
    if not isinstance(parsed, dict):
        raise APIError(f"'{name}' must be a JSON object", 400)
    # Keys are rendered unescaped by the twig, unlike the (SEMS-escaped) values.
    if any(not key or re.search(r'["\\\x00-\x1f]', key) for key in parsed):
        raise APIError(f"'{name}' contains an invalid name", 400)

    if name == CONTAINER_REGISTRY_AUTHS_VARIABLE:
        if len(parsed) > MAX_CONTAINER_REGISTRIES:
            raise APIError(f"At most {MAX_CONTAINER_REGISTRIES} container registries are allowed", 400)
        if not all(isinstance(v, dict) and isinstance(v.get("auth"), (str, type(None))) for v in parsed.values()):
            raise APIError("Each container registry needs an 'auth' string or null", 400)
    elif not all(isinstance(v, str) for v in parsed.values()):
        raise APIError("Each compose stack must be a YAML string", 400)


async def get_available_templates(selected_names: List[str]):
    try:
        if not SmartEMS.init_done():
            raise APIError("SmartEMS not initialized", 500)

        resp = {}
        uri = f"{SEMS_URL}/web/api/template/list"

        await post_async(
            uri,
            resp,
            _json={
                "page": 1,
                "rowsPerPage": 200,
                "sorting": [],
                "filters": {},
            },
            headers={"Authorization": f"Bearer {SmartEMS._token}"},
        )

        if resp[uri].status_code != 200:
            raise APIError(f"SEMS template fetch failed: {resp[uri].status_code}", 500)

        results = resp[uri].json().get("results", [])
        selected_set = set(selected_names)

        templates = []
        for template in results:
            device_type = template.get("deviceType", {}).get("name")
            production_name = template.get("representation") or template.get("name")

            if device_type in EDGE_ALLOWED_TYPES and production_name:
                templates.append({
                    "id": template.get("id"),
                    "name": template.get("name") or template.get("representation"),
                    "selected": production_name in selected_set,
                })

        return templates

    except APIError:
        raise
    except Exception as ex:
        raise APIError(f"Failed to fetch templates from SEMS: {str(ex)}", 500)


async def _ensure_config_test_device(template: Dict[str, Any], variables: Dict[str, str]) -> Any:
    """Return the id of the permanent SEMS-only test device, creating it or syncing its variables as needed."""
    device = await SmartEMS.get_device_by_serial(CONFIG_TEST_DEVICE_SERIAL, require_template=False)

    if device is None:
        created = await SmartEMS.create_device({
            "name": CONFIG_TEST_DEVICE_NAME,
            "serialNumber": CONFIG_TEST_DEVICE_SERIAL,
            "registrationId": CONFIG_TEST_DEVICE_SERIAL,
            "description": "Permanent device used only to check the platform config; not in IoT Hub or the DB.",
            "deviceType": str(template.get("deviceType", {}).get("id", SEMS_EDGE_GATEWAY_DEVICE_TYPE_ID)),
            "variables": [{"name": n, "variableValue": v} for n, v in variables.items()],
            "enabled": True,
            "staging": False,
            "template": template.get("id"),
        })
        device_id = created.get("id") if isinstance(created, dict) else None
        if device_id is None:
            device = await SmartEMS.get_device_by_serial(CONFIG_TEST_DEVICE_SERIAL, require_template=False)
            device_id = device["id"]
        logger.info(f"Created SEMS config test device {CONFIG_TEST_DEVICE_SERIAL} (id={device_id})")
        return device_id

    current = {v["name"]: v["variableValue"] for v in device.get("variables", [])}
    current_template_id = (device.get("template") or {}).get("id")
    if current != variables or current_template_id != template.get("id"):
        body = generate_resp_from_device_info(device)
        body["variables"] = [{"name": n, "variableValue": v} for n, v in variables.items()]
        body["template"] = template.get("id")
        await SmartEMS.edit_device(device["id"], body)
    return device["id"]


async def test_device_config(
    template_variables: Dict[str, str], azure_iot_edge_enabled: bool = True, azure_dps_enabled: bool = True
) -> Dict[str, Any]:
    """Render the bootstrap config on the permanent SEMS test device using the given platform variables."""
    variables = {k: str(v) for k, v in template_variables.items() if v}
    variables[AZURE_IOT_EDGE_ENABLED_VARIABLE] = "true" if azure_iot_edge_enabled else "false"
    # The permanent test device is a plain edge gateway.
    variables[EDGE_GATEWAY_VCC_VARIABLE] = "false"
    if azure_iot_edge_enabled and azure_dps_enabled:
        variables["azure_provisioning"] = "dps"
    else:
        variables["azure_provisioning"] = "manual"
        variables["device_connection_string"] = "HostName=config-test;DeviceId=config-test;SharedAccessKey=dGVzdA=="

    async with _config_test_lock:
        try:
            template, _ = await SmartEMS.get_platform_template(vcc=False)
            device_id = await _ensure_config_test_device(template, variables)
            await SmartEMS.device_config_download(device_id)
            return {"valid": True, "message": "The device configuration could be generated successfully."}
        except Exception as ex:
            return {"valid": False, "message": str(ex) or repr(ex)}


async def apply_platform_variables(template_variables: Dict[str, str], azure_iot_edge_enabled: bool) -> Dict[str, int]:
    """Write every global platform variable to all devices using the platform template."""
    variables = {
        name: str(value) for name, value in template_variables.items()
        if value and name not in DEVICE_TYPE_BOUND_VARIABLES
    }
    variables[AZURE_IOT_EDGE_ENABLED_VARIABLE] = "true" if azure_iot_edge_enabled else "false"
    # SEMS rejects blank values; blank globals are removed so the twig default applies.
    blank = [
        name for name, value in template_variables.items()
        if not value and name not in DEVICE_TYPE_BOUND_VARIABLES
    ]
    devices = await SmartEMS.apply_variables_to_platform_devices(variables, delete=blank)
    return {"devices": devices, "variables": len(variables) + len(blank)}


async def get_sems_compliance() -> Dict[str, Any]:
    devices = [d for d in await SmartEMS.get_all_devices() if d.get("serialNumber") != CONFIG_TEST_DEVICE_SERIAL]
    by_type: Dict[str, Dict[str, Any]] = {}
    for device in devices:
        name = (device.get("deviceType") or {}).get("name") or "Unknown"
        entry = by_type.setdefault(name, {"name": name, "total": 0, "with_template": 0, "without_template": 0})
        entry["total"] += 1
        entry["with_template" if has_platform_template(device) else "without_template"] += 1

    with_template = sum(t["with_template"] for t in by_type.values())
    return {
        "template_name": BOOTSTRAP_SEMS_TEMPLATE_NAME,
        "total": len(devices),
        "with_template": with_template,
        "without_template": len(devices) - with_template,
        "device_types": sorted(by_type.values(), key=lambda t: (-t["total"], t["name"])),
    }