from routers.platform_configuration.readiness import missing_required_variables, tpm_available

SEMS_SET = {
    "sems_device_user": "u",
    "sems_device_password": "p",
    "sems_device_url": "sems.example.com",
    "sems_polling_interval": "600",
    "sems_edgegatewayvcc": "false",
}


IOTEDGE_SET = {
    **SEMS_SET,
    "iotedge_registry_username": "u",
    "iotedge_registry_password": "p",
}


def test_sems_variables_fall_back_to_twig_defaults():
    assert missing_required_variables({}, azure_iot_edge_enabled=False, azure_dps_enabled=False) == []


def test_certificate_and_custom_variables_are_never_required():
    variables = {"sems_certificate": ""}
    assert missing_required_variables(variables, azure_iot_edge_enabled=False, azure_dps_enabled=False) == []


def test_iotedge_variables_only_required_when_enabled():
    assert missing_required_variables(SEMS_SET, azure_iot_edge_enabled=False, azure_dps_enabled=True) == []
    assert missing_required_variables(SEMS_SET, azure_iot_edge_enabled=True, azure_dps_enabled=False) == [
        "iotedge_registry_username",
        "iotedge_registry_password",
    ]


def test_dps_id_scope_is_required_only_while_dps_is_enabled():
    assert missing_required_variables(IOTEDGE_SET, azure_iot_edge_enabled=True, azure_dps_enabled=False) == []
    assert missing_required_variables(IOTEDGE_SET, azure_iot_edge_enabled=True, azure_dps_enabled=True) == [
        "iotedge_dps_id_scope"
    ]
    with_scope = {**IOTEDGE_SET, "iotedge_dps_id_scope": "0ne123"}
    assert missing_required_variables(with_scope, azure_iot_edge_enabled=True, azure_dps_enabled=True) == []


def test_blank_dps_id_scope_counts_as_missing():
    variables = {**IOTEDGE_SET, "iotedge_dps_id_scope": "  "}
    assert "iotedge_dps_id_scope" in missing_required_variables(
        variables, azure_iot_edge_enabled=True, azure_dps_enabled=True
    )


def test_tpm_needs_iotedge_dps_and_a_scope():
    scope = {"iotedge_dps_id_scope": "0ne123"}
    assert tpm_available(scope, azure_iot_edge_enabled=True, azure_dps_enabled=True)
    assert not tpm_available(scope, azure_iot_edge_enabled=True, azure_dps_enabled=False)
    assert not tpm_available(scope, azure_iot_edge_enabled=False, azure_dps_enabled=True)
    assert not tpm_available({}, azure_iot_edge_enabled=True, azure_dps_enabled=True)
    assert not tpm_available({"iotedge_dps_id_scope": "  "}, azure_iot_edge_enabled=True, azure_dps_enabled=True)
