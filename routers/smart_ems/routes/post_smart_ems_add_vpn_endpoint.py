from exceptions import InvalidInputError, SEMSError, UnmatchedDependency
from smart_ems import SmartEMS
from ..schemas import AddVpnEndpointRequest


def _unique_endpoint_name(requested_name: str, existing_names: set[str]) -> str:
    base_name = requested_name.strip()
    if base_name and base_name.casefold() not in existing_names:
        return base_name

    index = 2
    while f"{base_name} ({index})".casefold() in existing_names:
        index += 1
    return f"{base_name} ({index})"


def _gateway_access_tag_ids(device_info: dict) -> list[int]:
    return [tag["id"] for tag in device_info.get("accessTags", []) if isinstance(tag, dict) and "id" in tag]


def _vpn_endpoint_capacity(cidrlike: int | None) -> int | None:
    if not isinstance(cidrlike, int) or cidrlike < 1 or cidrlike > 32:
        return None
    return 2 ** (32 - cidrlike) - 1


def _id_list(values: list | None) -> list:
    if not values:
        return []
    return [value["id"] if isinstance(value, dict) and "id" in value else value for value in values]


def _existing_endpoint_payload(endpoint: dict, gateway_access_tags: list[int]) -> dict:
    access_tags = endpoint.get("accessTags", [])
    if access_tags and isinstance(access_tags[0], dict):
        access_tags = [tag["id"] for tag in access_tags if "id" in tag]
    elif not access_tags:
        access_tags = gateway_access_tags

    payload = {
        "name": endpoint.get("name"),
        "physicalIp": endpoint.get("physicalIp"),
        "virtualIpHostPart": endpoint.get("virtualIpHostPart"),
        "accessTags": access_tags,
    }
    if endpoint.get("description") is not None:
        payload["description"] = endpoint["description"]
    return payload


async def post_smart_ems_add_vpn_endpoint(device: str, request: AddVpnEndpointRequest):
    try:
        device_info = await SmartEMS.get_vpn_client_by_serial(device)
    except SEMSError as exc:
        if exc.status_code in (400, 404):
            device_info = None
        else:
            raise

    if device_info is None:
        device_info = await SmartEMS.get_device_by_serial(device, require_template=False)

    if device_info is None:
        raise InvalidInputError("Device not found in SMART EMS.", 404)

    communication_procedure = device_info.get("deviceType", {}).get("communicationProcedure")
    if communication_procedure not in ("vpnContainerClient", "edgeGatewayWithVpnContainerClient"):
        raise UnmatchedDependency("The device is not configured as a SMART EMS VPN container.", 400)

    existing_endpoints = device_info.get("endpointDevices") or []
    physical_ip = str(request.physicalIp)
    requested_name = request.name.strip()
    if not requested_name:
        raise InvalidInputError("Endpoint name cannot be empty.", 400)

    for endpoint in existing_endpoints:
        if endpoint.get("physicalIp") == physical_ip:
            raise InvalidInputError(
                "Endpoint IP address is already registered in the SMART EMS VPN container.",
                409,
            )

    gateway_access_tags = _gateway_access_tag_ids(device_info)
    existing_payload = [
        _existing_endpoint_payload(endpoint, gateway_access_tags)
        for endpoint in existing_endpoints
    ]

    used_host_parts = set()
    existing_names = set()
    for endpoint in existing_endpoints:
        name = endpoint.get("name")
        if isinstance(name, str):
            existing_names.add(name.strip().casefold())
        host_part = endpoint.get("virtualIpHostPart")
        try:
            if host_part is not None:
                used_host_parts.add(int(host_part))
        except (TypeError, ValueError):
            continue

    host_part = 1
    while host_part in used_host_parts:
        host_part += 1

    capacity = _vpn_endpoint_capacity(device_info.get("virtualSubnetCidr"))
    if capacity is not None and (len(existing_endpoints) >= capacity or host_part > capacity):
        raise InvalidInputError(
            f"The SMART EMS VPN subnet endpoint limit of {capacity} has been reached.",
            409,
        )

    name = _unique_endpoint_name(requested_name, existing_names)
    existing_payload.append({
        "name": name,
        "physicalIp": physical_ip,
        "virtualIpHostPart": host_part,
        "accessTags": gateway_access_tags,
    })

    body = {
        "name": device_info.get("name"),
        "labels": _id_list(device_info.get("labels")),
        "accessTags": gateway_access_tags,
        "staging": device_info.get("staging", False),
        "enabled": device_info.get("enabled", True),
        "virtualSubnetCidr": device_info.get("virtualSubnetCidr"),
        "masqueradeType": device_info.get("masqueradeType"),
        "masquerades": [
            {"subnet": masquerade["subnet"]}
            for masquerade in (device_info.get("masquerades") or [])
            if isinstance(masquerade, dict) and masquerade.get("subnet") is not None
        ],
        "variables": [
            {"name": variable["name"], "variableValue": variable["variableValue"]}
            for variable in (device_info.get("variables") or [])
            if isinstance(variable, dict) and "name" in variable
        ],
        "endpointDevices": existing_payload,
    }

    for key in (
        "serialNumber", "imsi", "imei", "registrationId", "endorsementKey",
        "hardwareVersion", "reinstallFirmware1", "reinstallFirmware2", "reinstallFirmware3",
        "reinstallConfig1", "reinstallConfig2", "reinstallConfig3", "requestDiagnoseData",
        "requestConfigData", "template",
    ):
        if key in device_info:
            value = device_info[key]
            if key == "template" and isinstance(value, dict):
                value = value.get("id")
            body[key] = value

    if "certificateBehaviours" in device_info:
        body["certificateBehaviours"] = device_info["certificateBehaviours"]

    edited = await SmartEMS.edit_device(device_info["id"], body)

    if not edited:
        raise SEMSError("Could not add endpoint device to SMART EMS.", 500)

    return {
        "name": name,
        "physicalIp": physical_ip,
        "virtualIpHostPart": host_part,
    }
