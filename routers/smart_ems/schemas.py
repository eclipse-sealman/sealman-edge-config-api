from datetime import datetime
from ipaddress import IPv4Address
import re
from pydantic import BaseModel, Field, RootModel, field_validator
from typing import Annotated, Any, List, Dict, Union, Literal ,Optional
from common_schemas import IPv4SubnetStr
from enum import Enum


class DeviceTags(BaseModel):
    deviceTags: Dict[str, Union[str, dict, None]]


class SemsAccessTag(BaseModel):
    toString: str
    id: str
    createdAt: str


class SemsAccessTags(RootModel[List[SemsAccessTag]]):
    pass


class SemsTimelog(BaseModel):
    toString: str
    id: str
    createdAt: str


class SemsTemplate(BaseModel):
    toString: str
    id: int
    createdAt: str
    updatedAt: str


class SemsInfo2(BaseModel):
    enabled: bool
    lastSeenAt: str
    hardwareVersion: str
    updateFirmware: bool
    semsTemplate: str
    firmwareVersion: str
    deviceTypeId: int
    deviceTypeName: str
    template: SemsTemplate | None = None
    description: str
    variables: List


class EdgeCommandUpdateStatus(BaseModel):
    cmdName: str
    status: Literal["pending", "success", "error", "critical", "expired"]
    created: str
    updated: str


class SemsFirmwareStatus(BaseModel):
    deviceFirmwareVersion: str
    deviceEnabled: bool
    deviceTemplate: str
    deviceLastSeen: str
    deviceHardwareVersion: str
    firmwareUpdateScheduled: bool
    configUpdateScheduled: bool
    edgeCommandStatus: List[EdgeCommandUpdateStatus]


class TemplateVariable(BaseModel):
    name: str
    variableValue: str


class LanConfigDeviceUpdate(BaseModel):
    serialNumber: str
    description: str
    template: int
    updateFirmware: bool
    updateConfig: bool
    getConfig: bool
    accessTags: List[str]
    enabled: bool
    variables: List[TemplateVariable]

class GeneratedDeviceConfig(RootModel[Dict[Any, Any]]):
    pass


class LanInterface(BaseModel):
    dhcp: bool
    ip: IPv4Address | None = None
    gw: IPv4Address | None = None
    dns: IPv4Address | None = None
    subnet: IPv4SubnetStr | None = None



class SemsUpdateLan(BaseModel):
    lan1: LanInterface | None = None
    lan2: LanInterface | None = None
    lan3: LanInterface | None = None


class SemsUpdateLanRes(BaseModel):
    updatedInterfaces: Dict[Literal["lan1", "lan2", "lan3"], LanInterface]


class AddVpnEndpointRequest(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=255)]
    physicalIp: IPv4Address


class AddVpnEndpointResult(BaseModel):
    name: str
    physicalIp: IPv4Address
    virtualIpHostPart: int


class InterfaceConfig(BaseModel):
    lan1: LanInterface
    lan2: LanInterface
    lan3: LanInterface


class SemsGetLan(BaseModel):
    interfaceConfig: InterfaceConfig


class CellularState(str, Enum):
    on = "on"
    off = "off"


class CellularInterface(BaseModel):
    apn: str | None = None
    pin: str | None = None
    access_number: str | None = None
    auth_method: str | None = None
    username: str | None = None
    password: str | None = None
    state: CellularState | None = None


class ConfigCellular(BaseModel):
    cellular: bool
    interface: CellularInterface


LanName = Literal["lan1", "lan2", "lan3"]


class NatRule(BaseModel):
    name: Annotated[str, Field(pattern=r'^[a-zA-Z0-9_]+$')]
    extIp: IPv4Address
    intIp: IPv4Address
    # extIp is added as an address on fromInterface; the machine with intIp is behind toInterface
    fromInterface: LanName = "lan2"
    toInterface: LanName = "lan3"
    # both: DNAT from -> to and SNAT back | dnat: DNAT only | snat: SNAT only
    mode: Literal["both", "dnat", "snat"] = "both"


class NatConfig(BaseModel):
    nat_enabled: bool
    nat_rules: List[NatRule] = []

    # Default the value to an empty string as opposed to None
    def get_nat_rules(self) -> List[NatRule]:
        if self.nat_rules is None:
            return []
        return self.nat_rules    

class DefinedVariable(BaseModel):
    name: str
    variableValue: str

class DeviceConfig(BaseModel):
    configurationVersion: str
    firmwareVersion: str
    minimumFirmareVersion: str | None # there is a typo in the key
    accessTagIds: List[int] = Field(default_factory=list)
    definedVariables: List[DefinedVariable] = Field(default_factory=list)
    reinstallConfig: bool
    requestConfigData: bool
    enabled: bool
    staging: bool
    configureVpnContainer: bool = False
    note: str | None
    lastModifiedDate: datetime


class DefaultSmartEMSTemplate(BaseModel):
    deviceType: str
    defaultConfig: DeviceConfig
    templateName: str

class ApplyDefaultTemplateResult(BaseModel):
    deviceId: str
    deviceTemplateName: str
    initTime: str
    vpnContainerConfigured: bool | None = None
    vpnContainerConfigError: str | None = None

class PortForwardingRule(BaseModel):
    name: str = Field(
        ...,
        pattern=r"^[a-zA-Z0-9_]+$",
        description="Rule name (ASCII, no spaces, no special characters)"
    )

    interface: Literal["lan1", "lan2", "lan3"]

    protocol: Literal["tcp", "udp", "both"] = "tcp"

    srcPort: int = Field(
        ...,
        ge=1,
        le=65535,
        description="Source port"
    )

    destAddr: IPv4Address

    destPort: int = Field(
        ...,
        ge=1,
        le=65535,
        description="Destination port"
    )


class PortForwardingConfig(BaseModel):
    rules: Optional[List[PortForwardingRule]] = []

    def get_rules(self) -> List[PortForwardingRule]:
        if self.rules is None:
            return []
        return self.rules


# The values are rendered into the device config as they are: only host names and IPv4 addresses are accepted.
_NTP_HOST_PATTERN = re.compile(
    r"(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
)
MAX_NTP_FALLBACK_SERVERS = 4


class NtpConfig(BaseModel):
    # empty: the device uses its default time source
    ntp_server: str = ""
    # space separated; empty: the default fallback servers of the SEMS config template
    fallback_servers: str = ""

    @field_validator("ntp_server")
    @classmethod
    def _check_ntp_server(cls, value: str) -> str:
        value = value.strip()
        if value and not _NTP_HOST_PATTERN.fullmatch(value):
            raise ValueError("ntp_server must be a host name or an IPv4 address")
        return value

    @field_validator("fallback_servers")
    @classmethod
    def _check_fallback_servers(cls, value: str) -> str:
        servers = value.split()
        if len(servers) > MAX_NTP_FALLBACK_SERVERS:
            raise ValueError(f"at most {MAX_NTP_FALLBACK_SERVERS} fallback servers are allowed")
        if any(not _NTP_HOST_PATTERN.fullmatch(server) for server in servers):
            raise ValueError("fallback_servers must be host names or IPv4 addresses separated by spaces")
        return " ".join(servers)
