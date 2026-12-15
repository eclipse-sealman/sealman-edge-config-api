from authorization.abac_permission_check import ABACPermissionCheck
from auth import require_admin
from authorization.permission_types import Device, Platform
from fastapi import Depends

from db.repos.device_config_state import DeviceConfigStateRepository
from db.repos.device_template import DeviceTemplateRepository
from db.repos.password_renewal_task import PasswordRenewalTaskRepository
from db.session import get_repository
from routers.base_api_router import BaseAPIRouter

from .routes.get_smart_ems_device_info import get_smart_ems_device_info as _get_smart_ems_device_info
from .routes.get_smart_ems_firmware_status import get_smart_ems_firmware_status as _get_smart_ems_firmware_status
from .routes.post_smart_ems_update_lan import post_smart_ems_update_lan as _post_smart_ems_update_lan
from .routes.post_smart_ems_add_vpn_endpoint import post_smart_ems_add_vpn_endpoint as _post_smart_ems_add_vpn_endpoint
from .routes.get_smart_ems_lan import get_smart_ems_lan as _get_smart_ems_lan
from .routes.post_smart_ems_config_cellular import post_smart_ems_config_cellular as _post_smart_ems_config_cellular
from .routes.get_smart_ems_config_cellular import get_smart_ems_config_cellular as _get_smart_ems_config_cellular
from .routes.get_smart_ems_device_config import get_smart_ems_device_config as _get_smart_ems_device_config
from .routes.post_smart_ems_config_nat import post_smart_ems_config_nat as _post_smart_ems_config_nat
from .routes.get_smart_ems_config_nat import get_smart_ems_config_nat as _get_smart_ems_config_nat
from .routes.get_smart_ems_default_template import get_smart_ems_default_template as _get_smart_ems_default_template
from .routes.post_smart_ems_apply_default_template import post_smart_ems_apply_default_template as _post_smart_ems_apply_default_template
from .schemas import (SemsInfo2, SemsFirmwareStatus,
                      SemsUpdateLan, SemsUpdateLanRes, SemsGetLan, ConfigCellular, CellularInterface,
                      GeneratedDeviceConfig, NatConfig, DefaultSmartEMSTemplate, ApplyDefaultTemplateResult)
from .routes.post_smart_ems_config_portforwarding import post_smart_ems_config_portforwarding
from .routes.get_smart_ems_config_portforwarding import get_smart_ems_config_portforwarding
from .routes.post_smart_ems_config_ntp import post_smart_ems_config_ntp
from .routes.get_smart_ems_config_ntp import get_smart_ems_config_ntp
from .schemas import NtpConfig, PortForwardingConfig, AddVpnEndpointRequest, AddVpnEndpointResult
from .device_config import service as device_config
from .device_config.schemas import ActivateConfigResponse, DeviceConfigStateResponse, SaveDesiredConfigResponse

smart_ems = BaseAPIRouter()


@smart_ems.get("/{device}/smartems/info", response_model=SemsInfo2, tags=["Smart-EMS"])
async def get_smart_ems_device_info(device: str,
                                    _=Depends(require_admin)):
    return await _get_smart_ems_device_info(device)


@smart_ems.get("/{device}/smartems/status", response_model=SemsFirmwareStatus, tags=["Smart-EMS"])
async def get_smart_ems_firmware_status(device: str,
                                        _=Depends(ABACPermissionCheck(Device.READ))):
    return await _get_smart_ems_firmware_status(device)


@smart_ems.post("/{device}/smartems/configure/lan", response_model=SemsUpdateLanRes, tags=["Smart-EMS"])
async def post_smart_ems_update_lan(device: str, lan_interface_conf: SemsUpdateLan,
                                    _=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await _post_smart_ems_update_lan(device, lan_interface_conf)

@smart_ems.post("/{device}/smartems/vpn/endpoints", response_model=AddVpnEndpointResult, tags=["Smart-EMS"])
async def post_smart_ems_add_vpn_endpoint(device: str, request: AddVpnEndpointRequest,
                                          _=Depends(ABACPermissionCheck(Device.VPN_CONNECT))):
    return await _post_smart_ems_add_vpn_endpoint(device, request)

@smart_ems.get("/{device}/smartems/config/lan", response_model=SemsGetLan, tags=["Smart-EMS"])
async def get_smart_ems_config_lan(device: str,
                                   _=Depends(ABACPermissionCheck(Device.READ))):
    return await _get_smart_ems_lan(device)


@smart_ems.get("/{device}/smartems/config/cellular", response_model=ConfigCellular, tags=["Smart-EMS"])
async def get_smart_ems_config_cellular(device: str,
                                        _=Depends(ABACPermissionCheck(Device.READ))):
    return await _get_smart_ems_config_cellular(device)


@smart_ems.post("/{device}/smartems/config/cellular", response_model=CellularInterface, tags=["Smart-EMS"])
async def post_smart_ems_config_cellular(device: str, cellular_interface: CellularInterface,
                                         _=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await _post_smart_ems_config_cellular(device, cellular_interface)


@smart_ems.get("/{device}/smartems/config/export", response_model=GeneratedDeviceConfig, tags=["Smart-EMS"])
async def get_smart_ems_device_config(device: str,
                                      _=Depends(ABACPermissionCheck(Device.READ))):
    return await _get_smart_ems_device_config(device)


@smart_ems.get("/{device}/smartems/config/nat", response_model=NatConfig, tags=["Smart-EMS"])
async def get_smart_ems_config_nat(device: str,
                                   _=Depends(ABACPermissionCheck(Device.READ))):
    return await _get_smart_ems_config_nat(device)


@smart_ems.post("/{device}/smartems/config/nat", response_model=NatConfig, tags=["Smart-EMS"])
async def post_smart_ems_config_nat(device: str, nat_config: NatConfig,
                                    _=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await _post_smart_ems_config_nat(device, nat_config)


@smart_ems.get("/smartems/default-template", response_model=DefaultSmartEMSTemplate, tags=["Smart-EMS"])
async def get_smart_ems_default_template(device_type: str,
                                         _=Depends(ABACPermissionCheck(Platform.CONFIG_READ, device_path=None))):
    return await _get_smart_ems_default_template(device_type)



@smart_ems.post("/{device}/smartems/apply-default-template", response_model=ApplyDefaultTemplateResult, tags=["Smart-EMS"])
async def post_smart_ems_apply_default_template(device: str,
                                                _=Depends(ABACPermissionCheck(Device.SMARTEMS_TEMPLATE_APPLY))):
    return await _post_smart_ems_apply_default_template(device)


@smart_ems.post("/{device}/smartems/config/port-forwarding", response_model=PortForwardingConfig, tags=["Smart-EMS"])
async def set_port_forwarding(device: str, config: PortForwardingConfig,
                              _=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await post_smart_ems_config_portforwarding(device, config)


@smart_ems.get("/{device}/smartems/config/port-forwarding", response_model=PortForwardingConfig, tags=["Smart-EMS"])
async def get_port_forwarding(device: str,
                              _=Depends(ABACPermissionCheck(Device.READ))):
    return await get_smart_ems_config_portforwarding(device)


@smart_ems.post("/{device}/smartems/config/ntp", response_model=NtpConfig, tags=["Smart-EMS"])
async def set_ntp(device: str, config: NtpConfig,
                  _=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await post_smart_ems_config_ntp(device, config)


@smart_ems.get("/{device}/smartems/config/ntp", response_model=NtpConfig, tags=["Smart-EMS"])
async def get_ntp(device: str,
                  _=Depends(ABACPermissionCheck(Device.READ))):
    return await get_smart_ems_config_ntp(device)


# Desired / applied device configuration: save only stores the configuration, activate writes it to SEMS.

@smart_ems.get("/{device}/smartems/config/state", response_model=DeviceConfigStateResponse, tags=["Smart-EMS"],
               response_model_exclude_none=False)
async def get_device_config_state(device: str,
                                  repo: DeviceConfigStateRepository = Depends(get_repository(DeviceConfigStateRepository)),
                                  template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
                                  _=Depends(ABACPermissionCheck(Device.READ))):
    return await device_config.get_state(device, repo, template_repo)


@smart_ems.put("/{device}/smartems/config/desired/lan", response_model=SaveDesiredConfigResponse, tags=["Smart-EMS"],
               response_model_exclude_none=False)
async def save_desired_lan(device: str, lan_interface_conf: SemsUpdateLan,
                           repo: DeviceConfigStateRepository = Depends(get_repository(DeviceConfigStateRepository)),
                           template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
                           _=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await device_config.save_section(device, "lan", lan_interface_conf, repo, template_repo)


@smart_ems.put("/{device}/smartems/config/desired/nat", response_model=SaveDesiredConfigResponse, tags=["Smart-EMS"],
               response_model_exclude_none=False)
async def save_desired_nat(device: str, nat_config: NatConfig,
                           repo: DeviceConfigStateRepository = Depends(get_repository(DeviceConfigStateRepository)),
                           template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
                           _=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await device_config.save_section(device, "nat", nat_config, repo, template_repo)


@smart_ems.put("/{device}/smartems/config/desired/port-forwarding", response_model=SaveDesiredConfigResponse,
               tags=["Smart-EMS"],
               response_model_exclude_none=False)
async def save_desired_port_forwarding(device: str, config: PortForwardingConfig,
                                       repo: DeviceConfigStateRepository = Depends(get_repository(DeviceConfigStateRepository)),
                                       template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
                                       _=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await device_config.save_section(device, "port_forwarding", config, repo, template_repo)


@smart_ems.put("/{device}/smartems/config/desired/cellular", response_model=SaveDesiredConfigResponse,
               tags=["Smart-EMS"], response_model_exclude_none=False)
async def save_desired_cellular(device: str, config: CellularInterface,
                                repo: DeviceConfigStateRepository = Depends(get_repository(DeviceConfigStateRepository)),
                                template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
                                _=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await device_config.save_section(device, "cellular", config, repo, template_repo)


@smart_ems.put("/{device}/smartems/config/desired/ntp", response_model=SaveDesiredConfigResponse,
               tags=["Smart-EMS"], response_model_exclude_none=False)
async def save_desired_ntp(device: str, config: NtpConfig,
                           repo: DeviceConfigStateRepository = Depends(get_repository(DeviceConfigStateRepository)),
                           template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
                           _=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await device_config.save_section(device, "ntp", config, repo, template_repo)


@smart_ems.post("/{device}/smartems/config/activate", response_model=ActivateConfigResponse, tags=["Smart-EMS"],
                response_model_exclude_none=False)
async def activate_device_config(device: str, apply_now: bool = False,
                                 repo: DeviceConfigStateRepository = Depends(get_repository(DeviceConfigStateRepository)),
                                 template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
                                 auth_context=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await device_config.activate(device, repo, template_repo, auth_context, apply_now)


@smart_ems.post("/{device}/smartems/config/apply-now", response_model=DeviceConfigStateResponse, tags=["Smart-EMS"],
                response_model_exclude_none=False)
async def apply_device_config_now(device: str,
                                  repo: DeviceConfigStateRepository = Depends(get_repository(DeviceConfigStateRepository)),
                                  template_repo: DeviceTemplateRepository = Depends(get_repository(DeviceTemplateRepository)),
                                  auth_context=Depends(ABACPermissionCheck(Device.NETWORK_WRITE))):
    return await device_config.apply_now(device, repo, template_repo, auth_context)
