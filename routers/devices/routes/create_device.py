from async_requests import get_async, put_async, delete_async, post_async
import logging
from smart_ems import SmartEMS
from exceptions import APIError, IoTBackendAPIError, SEMSError
from db.repos.device import DeviceRepository
from db.repos.device_template import DeviceTemplateRepository
from db.repos.base_deployment import BaseDeploymentRepository
from db.repos.platform_functions import PlatformFunctionsRepository
import asyncio
from smart_ems import generate_resp_from_device_info
from routers.devices.routes.get_devices import populate_cache_from_iot_hub_query
from constants import (
    IOT_HUB_NAME, BOOTSTRAP_SEMS_TEMPLATE_NAME, AZURE_IOT_EDGE_ENABLED_VARIABLE,
    BOOTSTRAP_SEMS_VCC_DEVICE_TYPE, EDGE_GATEWAY_VCC_VARIABLE,
)
from helper import encode_iothub_id, get_iothub_auth_headers
from routers.platform_configuration.readiness import missing_required_variables, tpm_available
from routers.platform_configuration.base_deployment import get_base_deployment

logger = logging.getLogger("EdgeConfigAPI")

IOT_HUB_API_VERSION = "2021-04-12"


async def apply_base_deployment(
    encoded_device: str,
    headers: dict,
    template_repo: DeviceTemplateRepository,
    base_deployment_repo: BaseDeploymentRepository,
) -> None:
    """Sets the SEALMAN base deployment manifest directly on the IoT Edge device, without any tag or automatic deployment."""
    base_deployment = await get_base_deployment(template_repo, base_deployment_repo)
    url = f"https://{IOT_HUB_NAME}/devices/{encoded_device}/applyConfigurationContent?api-version={IOT_HUB_API_VERSION}"
    responses = {}
    await post_async(url, responses, _json=base_deployment["manifest"]["content"], headers=headers, timeout=15)
    resp = responses[url]
    if resp.status_code not in (200, 204):
        raise IoTBackendAPIError(resp.text, resp.status_code)


async def _vpn_defaults(template: dict) -> dict:
    """SEMS requires the VPN fields on devices of VPN device types; they default to the device type values."""
    device_type = template.get("deviceType") or {}
    if "virtualSubnetCidr" not in device_type or "masqueradeType" not in device_type:
        device_type = await SmartEMS.get_device_type(BOOTSTRAP_SEMS_VCC_DEVICE_TYPE)
    return {
        "virtualSubnetCidr": device_type.get("virtualSubnetCidr"),
        "masqueradeType": device_type.get("masqueradeType") or "disabled",
    }


async def create_device(
    device_id: str,
    body: dict,
    repo: DeviceRepository,
    template_repo: DeviceTemplateRepository,
    functions_repo: PlatformFunctionsRepository,
    base_deployment_repo: BaseDeploymentRepository,
    *,
    refresh_cache: bool = True,
    require_hub_device: bool = False,
    enforce_required_fields: bool = True,
):
    encoded_device = encode_iothub_id(device_id)
    auth_type = body.get("authType")
    is_dps = auth_type == "tpm"
    metadata = body.get("meta", {})
    type_id = body.get("type_id") or "default"
    # Only TPM/DPS devices may carry a registration ID.
    registration_id = (body.get("registrationId") or "").strip() if is_dps else ""

    # 1. PRE-CHECK
    platform_variables = await template_repo.get_template_variables()
    functions = await functions_repo.get_functions()
    missing = missing_required_variables(
        platform_variables, functions.azure_iot_edge_enabled, functions.azure_dps_enabled
    )
    if missing:
        raise APIError(
            f"The platform is not fully configured. Missing device settings: {', '.join(missing)}", 400
        )
    if is_dps and not tpm_available(platform_variables, functions.azure_iot_edge_enabled, functions.azure_dps_enabled):
        raise APIError(
            "TPM provisioning is not enabled: DPS must be enabled in the Azure IoT Edge settings with a DPS ID scope; "
            "use auth type sas instead",
            400,
        )

    if await repo.device_exists(device_id):
        raise APIError(f"Device {device_id} already exists", 409)

    sems_device = await SmartEMS.get_device_by_serial(device_id, require_template=False)
    # An already existing SEMS device keeps its device type; new ones follow the global switch.
    if sems_device:
        vcc = (sems_device.get("deviceType") or {}).get("name") == BOOTSTRAP_SEMS_VCC_DEVICE_TYPE
    else:
        vcc = platform_variables.get(EDGE_GATEWAY_VCC_VARIABLE) == "true"
    if is_dps and not registration_id and not (sems_device and sems_device.get("registrationId")):
        raise APIError(
            "No registration ID entered and device is not already provisioned", 400
        )

    created_in_db = False
    created_in_iothub = False
    headers = {}

    try:
        # 2. INSERT DB
        device = await repo.create_device(
            device_id, metadata, type_id=type_id, enforce_required_fields=enforce_required_fields
        )
        created_in_db = True

        # 3. REGISTER IN IoTHub
        url = f"https://{IOT_HUB_NAME}/devices/{encoded_device}?api-version={IOT_HUB_API_VERSION}"
        headers = get_iothub_auth_headers()

        # A hub device that exists before this call is not created again, keeps its
        # current deployment and is never deleted by the rollback below.
        responses = {}
        await asyncio.gather(get_async(url, responses, headers=headers))
        resp = responses[url]
        if resp.status_code not in [200, 404]:
            raise IoTBackendAPIError(resp.text, resp.status_code)
        iothub_device = resp.json() if resp.status_code == 200 else None
        if require_hub_device and iothub_device is None:
            raise IoTBackendAPIError(f"Hub device {device_id} not found", 404)

        # The connection string needs the SAS key of an existing hub device.
        if iothub_device is not None and not is_dps:
            hub_auth_type = (iothub_device.get("authentication") or {}).get("type")
            if hub_auth_type != "sas":
                raise APIError(
                    f"Hub device {device_id} has no SAS key; authentication type {hub_auth_type} is not supported",
                    400,
                )

        if iothub_device is None:
            body_req = {
                "deviceId": device_id,
                "authentication": {
                    "type": "sas",
                    "symmetricKey": {"primaryKey": None, "secondaryKey": None}
                },
                "capabilities": {
                    "iotEdge": True
                }
            }
            responses = {}
            await asyncio.gather(put_async(url, responses, _json=body_req, headers=headers))
            resp = responses[url]

            # 409: another caller created the hub device after the lookup above.
            if resp.status_code not in [200, 201, 409]:
                raise IoTBackendAPIError(resp.text, resp.status_code)
            if resp.status_code != 409:
                created_in_iothub = True
                await apply_base_deployment(encoded_device, headers, template_repo, base_deployment_repo)

        # 4. GET CONNECTION STRING FROM IoTHub (manual provisioning only)
        connection_string = None
        if not is_dps:
            if iothub_device is None:
                responses = {}
                await asyncio.gather(get_async(url, responses, headers=headers))
                resp = responses[url]

                if resp.status_code != 200:
                    raise IoTBackendAPIError(resp.text, resp.status_code)

                iothub_device = resp.json()
            primary_key = iothub_device["authentication"]["symmetricKey"]["primaryKey"]
            connection_string = f"HostName={IOT_HUB_NAME};DeviceId={device_id};SharedAccessKey={primary_key}"

        # 5. REGISTER IN SEMS
        # Global platform variables, assigned to every created device.
        global_variables = dict(await template_repo.get_template_variables())
        global_variables[AZURE_IOT_EDGE_ENABLED_VARIABLE] = "true" if functions.azure_iot_edge_enabled else "false"
        # Per-device variables (user input + derived).
        # The template renders the azure block only for "manual" or "dps".
        device_variables = {"azure_provisioning": "dps" if is_dps else "manual"}
        if not is_dps:
            device_variables["device_connection_string"] = connection_string

        template, device_type_id = await SmartEMS.get_platform_template(vcc)
        template_id = template.get("id")
        if template_id is None:
            raise SEMSError(f"SEMS template '{BOOTSTRAP_SEMS_TEMPLATE_NAME}' not found", 500)
        logger.info(f"Found template '{BOOTSTRAP_SEMS_TEMPLATE_NAME}' with id: {template_id} (vpn container client: {vcc})")

        # The device always gets the platform template, so it always receives the global variables.
        variables_to_set = dict(global_variables)
        if is_dps:
            variables_to_set.pop("device_connection_string", None)
        variables_to_set.update(device_variables)
        # The template renders the VPN container client from the actual device type, not from the global switch.
        variables_to_set[EDGE_GATEWAY_VCC_VARIABLE] = "true" if vcc else "false"

        # Remove empty values before sending to SEMS.
        variables_to_set = {k: str(v) for k, v in variables_to_set.items() if v}

        if sems_device:
            clean_body = generate_resp_from_device_info(sems_device)
            variables = clean_body.get("variables", [])

            existing_value = None
            for var in variables:
                if var["name"] == "device_connection_string":
                    existing_value = var.get("variableValue")
                    break

            if not is_dps and existing_value and existing_value != connection_string:
                raise SEMSError("SEMS device already has different connection string", 400)

            # Merge required values into existing variable list by name.
            merged_variables = {var.get("name"): var.get("variableValue") for var in variables if var.get("name")}
            merged_variables.update(variables_to_set)
            clean_body["variables"] = [
                {"name": name, "variableValue": value}
                for name, value in merged_variables.items()
            ]
            if registration_id:
                clean_body["registrationId"] = registration_id
            clean_body["template"] = template_id
            clean_body["enabled"] = True
            clean_body["reinstallConfig1"] = True
            await SmartEMS.edit_device(sems_device["id"], clean_body)

        else:
            payload = {
                "name": device_id,
                "serialNumber": device_id,
                "imei": body.get("imei"),
                "model": body.get("model"),
                "registrationId": registration_id or None,
                "endorsementKey": body.get("endorsementKey"),
                "hardwareVersion": body.get("hardwareVersion"),
                "description": body.get("description", ""),
                "deviceType": str(device_type_id),
                **(await _vpn_defaults(template) if vcc else {}),
                "variables": [
                    {"name": name, "variableValue": value}
                    for name, value in variables_to_set.items()
                ],
                "enabled": True,
                "staging": False,
                "template": template_id,
                "reinstallConfig1": True,
            }
            await SmartEMS.create_device(payload)

        # 6. SUCCESS
        if refresh_cache:
            await populate_cache_from_iot_hub_query(repo)
        return device

    except (Exception, asyncio.CancelledError) as e:
        if created_in_iothub:
            try:
                del_url = f"https://{IOT_HUB_NAME}/devices/{encoded_device}?api-version={IOT_HUB_API_VERSION}"
                responses = {}
                await asyncio.gather(delete_async(del_url, responses, headers=headers))
            except:
                pass
        if created_in_db:
            await repo.delete_device(device_id)
        raise e