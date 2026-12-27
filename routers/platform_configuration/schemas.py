from datetime import datetime
from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Any, Dict, List, Literal, Optional


# ---------- Templates ----------

class TemplateInfo(BaseModel):
    id: int
    name: str
    selected: bool


class TemplateListResponse(BaseModel):
    templates: List[TemplateInfo]


class SelectedTemplatesRequest(BaseModel):
    templates: List[str]


# ---------- Device Template Variables ----------

class TemplateVariableListResponse(BaseModel):
    variables: Dict[str, str]


class SetTemplateVariableRequest(BaseModel):
    value: str


class TestDeviceConfigResponse(BaseModel):
    valid: bool
    message: str


class ApplyTemplateVariablesResponse(BaseModel):
    devices: int
    variables: int


class NetworkVariablesMigrationDevice(BaseModel):
    device: str
    # migrated: variables replaced | needs_attention: left as they are, see problems | failed: SEMS call failed
    status: Literal["migrated", "needs_attention", "failed"]
    problems: List[str] = []


class NetworkVariablesMigrationResponse(BaseModel):
    devices: int
    migrated: int
    unchanged: int
    needs_attention: int
    failed: int
    # only the devices which were not left unchanged
    results: List[NetworkVariablesMigrationDevice]


class SemsComplianceDeviceType(BaseModel):
    name: str
    total: int
    with_template: int
    without_template: int


class SemsComplianceResponse(BaseModel):
    template_name: str
    total: int
    with_template: int
    without_template: int
    device_types: List[SemsComplianceDeviceType]


class IoTHubInfo(BaseModel):
    hostname: Optional[str] = None


class DeviceCreationReadiness(BaseModel):
    ready: bool
    missing: List[str]
    # False until a DPS ID scope is configured; devices can then only use SAS.
    tpm_available: bool


# ---------- Base Deployment ----------

class BaseDeploymentModule(BaseModel):
    name: str
    image: str
    restart_policy: Literal["always", "never", "on-failure", "on-unhealthy"] = "always"
    status: Literal["running", "stopped"] = "running"
    # Docker create options as a JSON string; empty for none.
    create_options: str = ""
    env: Dict[str, str] = Field(default_factory=dict)
    # Desired properties of the module twin.
    twin: Dict[str, Any] = Field(default_factory=dict)


class BaseDeploymentUpdate(BaseModel):
    modules: List[BaseDeploymentModule]
    # Environment of the edgeHub system module; omitted keeps the saved one.
    edge_hub_env: Optional[Dict[str, str]] = None


class BaseDeploymentResponse(BaseModel):
    modules: List[BaseDeploymentModule]
    edge_hub_env: Dict[str, str]
    manifest: Dict[str, Any]
    # False while the shipped default is shown and nothing has been saved yet.
    stored: bool


# ---------- Platform Functions ----------

class PlatformFunctions(BaseModel):
    network_scan_enabled: bool
    azure_iot_edge_enabled: bool
    azure_dps_enabled: bool = True


# ---------- Device Discovery ----------

class DeviceDiscoveryMetadataEntry(BaseModel):
    field: str = Field(min_length=1)
    tag: Optional[str] = Field(None, min_length=1)
    default: Optional[Any] = None

    @model_validator(mode="after")
    def check_source(self):
        if self.tag is None and self.default is None:
            raise ValueError("A metadata map entry needs a tag or a default")
        return self


class DeviceDiscovery(BaseModel):
    enabled: bool
    # Both go into the IoT Hub query, hence the restrictions.
    tag_filter_name: Optional[str] = Field(None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    tag_filter_value: Optional[str] = None
    metadata_map: List[DeviceDiscoveryMetadataEntry] = []
    device_type_id: str = "default"
    attempt_limit: int = Field(5, ge=1, le=100)

    @field_validator("tag_filter_value")
    @classmethod
    def check_no_quote(cls, value):
        if value is not None and "'" in value:
            raise ValueError("The tag filter value must not contain '")
        return value

    @field_validator("metadata_map")
    @classmethod
    def check_unique_fields(cls, entries):
        if len({entry.field for entry in entries}) != len(entries):
            raise ValueError("Each field can have only one metadata map entry")
        return entries

    @model_validator(mode="after")
    def check_tag_filter(self):
        if (self.tag_filter_name is None) != (self.tag_filter_value is None):
            raise ValueError("The tag filter name and value must be set together")
        return self


class FailedDiscoveredDevice(BaseModel):
    device_id: str
    attempts: int
    failed_step: Optional[str]
    error_code: Optional[int]
    error_text: Optional[str]
    first_seen: datetime
    last_attempt: Optional[datetime]
