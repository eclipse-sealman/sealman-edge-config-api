from dataclasses import asdict

from typing import List

from fastapi import Depends, HTTPException
from routers.base_api_router import BaseAPIRouter
from db.repos.device_discovery import DeviceDiscoveryRepository, DeviceDiscoverySettings
from db.repos.device_template import DeviceTemplateRepository
from db.repos.device_type import DeviceTypeRepository
from db.repos.platform_functions import PlatformFunctionSettings, PlatformFunctionsRepository
from db.session import get_repository
from exceptions import APIError
from smart_ems import SmartEMS

from .schemas import (
    PlatformFunctions,
    TemplateListResponse,
    SelectedTemplatesRequest,
    TemplateVariableListResponse,
    SetTemplateVariableRequest,
    TestDeviceConfigResponse,
    ApplyTemplateVariablesResponse,
    NetworkVariablesMigrationResponse,
    SemsComplianceResponse,
    IoTHubInfo,
    DeviceCreationReadiness,
    BaseDeploymentUpdate,
    BaseDeploymentResponse,
    DeviceDiscovery,
    FailedDiscoveredDevice,
)

from .service import (
    apply_platform_variables,
    get_available_templates,
    get_sems_compliance,
    test_device_config,
    validate_template_variable,
)
from .readiness import missing_required_variables, tpm_available
from .network_variables_migration import migrate_network_variables
from .base_deployment import get_base_deployment, save_base_deployment, rerender_stored_base_deployment
from bootstrap.base_deployment_manifest import MANIFEST_VARIABLES
from db.repos.base_deployment import BaseDeploymentRepository

from authorization.abac_permission_check import ABACAnyPermissionCheck, ABACPermissionCheck
from authorization.permission_types import Device, Platform
from constants import AZURE_IOT_EDGE_ENABLED_VARIABLE, IOT_HUB_NAME


platform_config = BaseAPIRouter(
    prefix="/platform",
    tags=["Platform Configuration"]
)


# ==================== TEMPLATES ====================

@platform_config.get("/devices/available-templates", response_model=TemplateListResponse)
async def get_available_templates_route(
    repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_READ, device_path=None)),
):
    selected = await repo.get_selected_templates()
    templates = await get_available_templates(selected)
    return {"templates": templates}


@platform_config.post("/devices/selected-templates")
async def update_selected_templates(
    request: SelectedTemplatesRequest,
    repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    await repo.save_selected_templates(request.templates)
    return {"status": "updated"}


# ==================== DEVICE TEMPLATE VARIABLES ====================

@platform_config.get("/device-template-variables", response_model=TemplateVariableListResponse)
async def get_template_variables(
    repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_READ, device_path=None)),
):
    variables = await repo.get_template_variables()
    return TemplateVariableListResponse(variables=variables)


@platform_config.put("/device-template-variables/{name}", response_model=TemplateVariableListResponse)
async def set_template_variable(
    name: str,
    request: SetTemplateVariableRequest,
    repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    base_deployment_repo: BaseDeploymentRepository = Depends(get_repository(BaseDeploymentRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    validate_template_variable(name, request.value)
    variables = await repo.set_template_variable(name, request.value)
    if name in MANIFEST_VARIABLES:
        await rerender_stored_base_deployment(repo, base_deployment_repo)
    if request.value == "":
        # SEMS rejects blank variable values; the twig default applies once the variable is gone.
        await SmartEMS.delete_variable_for_all_devices(name=name)
    else:
        await SmartEMS.set_variable_for_all_devices(name=name, value=request.value)
    return TemplateVariableListResponse(variables=variables)


@platform_config.delete("/device-template-variables/{name}")
async def delete_template_variable(
    name: str,
    repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    base_deployment_repo: BaseDeploymentRepository = Depends(get_repository(BaseDeploymentRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    await repo.delete_template_variable(name)
    if name in MANIFEST_VARIABLES:
        await rerender_stored_base_deployment(repo, base_deployment_repo)
    await SmartEMS.delete_variable_for_all_devices(name=name)
    return {"status": "deleted"}


@platform_config.post("/device-template-variables/apply", response_model=ApplyTemplateVariablesResponse)
async def apply_template_variables(
    repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    functions_repo: PlatformFunctionsRepository = Depends(get_repository(PlatformFunctionsRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    functions = await functions_repo.get_functions()
    return await apply_platform_variables(await repo.get_template_variables(), functions.azure_iot_edge_enabled)


# One-time: devices which still hold the former NAT / port forwarding variables.
@platform_config.post("/device-network-variables/migrate", response_model=NetworkVariablesMigrationResponse)
async def migrate_device_network_variables(
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    return await migrate_network_variables()


@platform_config.get("/sems-compliance", response_model=SemsComplianceResponse)
async def get_sems_compliance_route(
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_READ, device_path=None)),
):
    return await get_sems_compliance()


# Readable by device creators as well, so the create dialog can explain why creation is blocked.
@platform_config.get("/device-creation-readiness", response_model=DeviceCreationReadiness)
async def get_device_creation_readiness(
    repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    functions_repo: PlatformFunctionsRepository = Depends(get_repository(PlatformFunctionsRepository)),
    _ = Depends(ABACAnyPermissionCheck(Platform.CONFIG_READ, Device.CREATE)),
):
    variables = await repo.get_template_variables()
    functions = await functions_repo.get_functions()
    missing = missing_required_variables(variables, functions.azure_iot_edge_enabled, functions.azure_dps_enabled)
    return DeviceCreationReadiness(
        ready=not missing,
        missing=missing,
        tpm_available=tpm_available(variables, functions.azure_iot_edge_enabled, functions.azure_dps_enabled),
    )


@platform_config.post("/test-device-config", response_model=TestDeviceConfigResponse)
async def test_device_config_route(
    repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    functions_repo: PlatformFunctionsRepository = Depends(get_repository(PlatformFunctionsRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    functions = await functions_repo.get_functions()
    return await test_device_config(
        await repo.get_template_variables(),
        functions.azure_iot_edge_enabled,
        functions.azure_dps_enabled,
    )


# ==================== BASE DEPLOYMENT ====================

@platform_config.get("/base-deployment", response_model=BaseDeploymentResponse, response_model_exclude_none=False)
async def get_base_deployment_route(
    template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    repo: BaseDeploymentRepository = Depends(get_repository(BaseDeploymentRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_READ, device_path=None)),
):
    return await get_base_deployment(template_repo, repo)


@platform_config.put("/base-deployment", response_model=BaseDeploymentResponse, response_model_exclude_none=False)
async def save_base_deployment_route(
    request: BaseDeploymentUpdate,
    template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    repo: BaseDeploymentRepository = Depends(get_repository(BaseDeploymentRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    return await save_base_deployment(
        [m.model_dump() for m in request.modules], request.edge_hub_env, template_repo, repo
    )


@platform_config.delete("/base-deployment", response_model=BaseDeploymentResponse, response_model_exclude_none=False)
async def reset_base_deployment_route(
    template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
    repo: BaseDeploymentRepository = Depends(get_repository(BaseDeploymentRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    await repo.delete()
    return await get_base_deployment(template_repo, repo)


# ==================== IOT HUB ====================

@platform_config.get("/iot-hub", response_model=IoTHubInfo)
async def get_iot_hub(
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_READ, device_path=None)),
):
    return IoTHubInfo(hostname=IOT_HUB_NAME or None)


# ==================== PLATFORM FUNCTIONS ====================

# Readable by every signed-in user: the UI needs it to decide which functions to offer at all.
@platform_config.get("/functions", response_model=PlatformFunctions)
async def get_platform_functions(
    repo: PlatformFunctionsRepository = Depends(get_repository(PlatformFunctionsRepository)),
):
    return asdict(await repo.get_functions())


@platform_config.put("/functions", response_model=PlatformFunctions)
async def update_platform_functions(
    request: PlatformFunctions,
    repo: PlatformFunctionsRepository = Depends(get_repository(PlatformFunctionsRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    new_settings = PlatformFunctionSettings(**request.model_dump())
    if new_settings.azure_iot_edge_enabled != (await repo.get_functions()).azure_iot_edge_enabled:
        # Pushed before saving so a SEMS failure leaves the old state and the change can be retried.
        await SmartEMS.set_variable_for_all_devices(
            name=AZURE_IOT_EDGE_ENABLED_VARIABLE,
            value="true" if new_settings.azure_iot_edge_enabled else "false",
        )
    return asdict(await repo.save_functions(new_settings))


# ==================== DEVICE DISCOVERY ====================

@platform_config.get("/device-discovery", response_model=DeviceDiscovery, response_model_exclude_none=False)
async def get_device_discovery(
    repo: DeviceDiscoveryRepository = Depends(get_repository(DeviceDiscoveryRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_READ, device_path=None)),
):
    return asdict(await repo.get_settings())


@platform_config.put("/device-discovery", response_model=DeviceDiscovery, response_model_exclude_none=False)
async def update_device_discovery(
    request: DeviceDiscovery,
    repo: DeviceDiscoveryRepository = Depends(get_repository(DeviceDiscoveryRepository)),
    device_type_repo: DeviceTypeRepository = Depends(get_repository(DeviceTypeRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    device_type = await device_type_repo.get_device_type(request.device_type_id)
    if device_type is None:
        raise APIError(f"DeviceType '{request.device_type_id}' not found", 400)
    if request.enabled:
        mapped = {entry.field for entry in request.metadata_map}
        missing = sorted(
            key for key, definition in device_type["fields"].items()
            if definition.get("required") and definition.get("default") is None and key not in mapped
        )
        if missing:
            raise APIError(
                f"Device discovery needs a metadata map entry for the required fields: {', '.join(missing)}", 400
            )
    return asdict(await repo.save_settings(DeviceDiscoverySettings(**request.model_dump())))


@platform_config.get(
    "/device-discovery/failed-devices",
    response_model=List[FailedDiscoveredDevice],
    response_model_exclude_none=False,
)
async def get_failed_discovered_devices(
    repo: DeviceDiscoveryRepository = Depends(get_repository(DeviceDiscoveryRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_READ, device_path=None)),
):
    return [asdict(device) for device in await repo.list_failed()]


@platform_config.post("/device-discovery/failed-devices/{device_id}/retry", response_model_exclude_none=False)
async def retry_discovered_device(
    device_id: str,
    repo: DeviceDiscoveryRepository = Depends(get_repository(DeviceDiscoveryRepository)),
    _ = Depends(ABACPermissionCheck(Platform.CONFIG_WRITE, device_path=None)),
):
    if not await repo.retry(device_id):
        raise HTTPException(status_code=404, detail=f"Discovered device '{device_id}' not found")
    return {"status": "queued"}
