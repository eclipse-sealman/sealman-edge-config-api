from bootstrap.template_defaults import read_template_defaults

# Optional by design: sems_certificate, container registries, static compose deployments and custom variables.
SEMS_REQUIRED_VARIABLES = (
    "sems_device_user",
    "sems_device_password",
    "sems_device_url",
    "sems_polling_interval",
    "sems_edgegatewayvcc",
)
IOTEDGE_REQUIRED_VARIABLES = (
    "iotedge_registry_url",
    "iotedge_registry_username",
    "iotedge_registry_password",
    "edge_agent_image",
)
# Required only while DPS provisioning is supported. Its twig default is a dummy, so it never counts as configured.
DPS_ID_SCOPE_VARIABLE = "iotedge_dps_id_scope"


def tpm_available(variables: dict[str, str], azure_iot_edge_enabled: bool, azure_dps_enabled: bool) -> bool:
    """New devices may only use TPM (DPS) when IoT Edge and DPS are enabled and a DPS ID scope is set."""
    return (
        azure_iot_edge_enabled
        and azure_dps_enabled
        and bool((variables.get(DPS_ID_SCOPE_VARIABLE) or "").strip())
    )


def missing_required_variables(
    variables: dict[str, str], azure_iot_edge_enabled: bool, azure_dps_enabled: bool
) -> list[str]:
    """Required variables that neither carry a value nor fall back to a non-empty twig default."""
    defaults = read_template_defaults()
    required = SEMS_REQUIRED_VARIABLES
    if azure_iot_edge_enabled:
        required += IOTEDGE_REQUIRED_VARIABLES
        if azure_dps_enabled:
            required += (DPS_ID_SCOPE_VARIABLE,)

    def is_set(name: str) -> bool:
        if (variables.get(name) or "").strip():
            return True
        return name != DPS_ID_SCOPE_VARIABLE and bool(defaults.get(name))

    return [name for name in required if not is_set(name)]
