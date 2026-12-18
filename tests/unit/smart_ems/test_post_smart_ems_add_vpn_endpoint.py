import pytest

from exceptions import InvalidInputError, SEMSError, UnmatchedDependency
from routers.smart_ems.routes.post_smart_ems_add_vpn_endpoint import post_smart_ems_add_vpn_endpoint
from routers.smart_ems.schemas import AddVpnEndpointRequest


@pytest.fixture
def vpn_container_device():
    return {
        "id": 413,
        "name": "DEU_Reply_Munich_GEA_Test Device_#22006274",
        "serialNumber": "22006274",
        "enabled": True,
        "staging": False,
        "labels": [],
        "accessTags": [{"id": 5}, {"id": 25}],
        "variables": [],
        "description": "Test device",
        "template": {"id": 21, "representation": "VPN_CONTAINER_TEMPLATE"},
        "deviceType": {"communicationProcedure": "edgeGatewayWithVpnContainerClient"},
        "masqueradeType": "default",
        "masquerades": [],
        "virtualSubnetCidr": 26,
        "reinstallFirmware1": False,
        "reinstallConfig1": False,
        "requestConfigData": False,
        "endorsementKey": None,
        "registrationId": None,
        "hardwareVersion": None,
        "certificateBehaviours": [{
            "certificateType": 1,
            "generateCertificate": False,
            "revokeCertificate": False,
        }],
        "endpointDevices": [
            {
                "name": "Existing",
                "physicalIp": "192.168.0.17",
                "virtualIpHostPart": 1,
                "description": "Existing endpoint",
                "accessTags": [{"id": 5}, {"id": 25}],
            },
            {
                "name": "Other",
                "physicalIp": "192.168.0.18",
                "virtualIpHostPart": 2,
                "accessTags": [{"id": 25}],
            },
        ],
    }


@pytest.mark.asyncio
async def test_adds_endpoint_with_unique_name_and_smallest_free_host_part(vpn_container_device, mocker):
    mocker.patch("smart_ems.SmartEMS.get_vpn_client_by_serial", return_value=vpn_container_device)
    edit_device = mocker.patch("smart_ems.SmartEMS.edit_device", return_value=True)

    result = await post_smart_ems_add_vpn_endpoint(
        "22006274",
        AddVpnEndpointRequest(name="Existing", physicalIp="192.168.0.30"),
    )

    assert result == {"name": "Existing (2)", "physicalIp": "192.168.0.30", "virtualIpHostPart": 3}
    edit_device.assert_awaited_once()
    device_id, body = edit_device.call_args.args
    assert device_id == 413
    assert body["reinstallConfig1"] is False
    assert body["reinstallFirmware1"] is False
    assert body["requestConfigData"] is False
    assert body["certificateBehaviours"] == [{
        "certificateType": 1,
        "generateCertificate": False,
        "revokeCertificate": False,
    }]
    assert body["endpointDevices"] == [
        {
            "name": "Existing",
            "physicalIp": "192.168.0.17",
            "virtualIpHostPart": 1,
            "accessTags": [5, 25],
            "description": "Existing endpoint",
        },
        {
            "name": "Other",
            "physicalIp": "192.168.0.18",
            "virtualIpHostPart": 2,
            "accessTags": [25],
        },
        {
            "name": "Existing (2)",
            "physicalIp": "192.168.0.30",
            "virtualIpHostPart": 3,
            "accessTags": [5, 25],
        },
    ]


@pytest.mark.asyncio
async def test_rejects_endpoint_when_subnet_capacity_is_full(vpn_container_device, mocker):
    vpn_container_device["virtualSubnetCidr"] = 30
    vpn_container_device["endpointDevices"] = [
        {"name": f"Endpoint {host_part}", "physicalIp": f"192.168.0.{host_part}", "virtualIpHostPart": host_part, "accessTags": [{"id": 25}]}
        for host_part in (1, 2, 3)
    ]
    mocker.patch("smart_ems.SmartEMS.get_vpn_client_by_serial", return_value=vpn_container_device)
    edit_device = mocker.patch("smart_ems.SmartEMS.edit_device", return_value=True)

    with pytest.raises(InvalidInputError) as exc:
        await post_smart_ems_add_vpn_endpoint(
            "22006274",
            AddVpnEndpointRequest(name="One more", physicalIp="192.168.0.30"),
        )

    assert exc.value.status_code == 409
    assert "endpoint limit" in exc.value.message["message"]
    edit_device.assert_not_awaited()


@pytest.mark.asyncio
async def test_allows_last_available_subnet_slot(vpn_container_device, mocker):
    vpn_container_device["virtualSubnetCidr"] = 30
    mocker.patch("smart_ems.SmartEMS.get_vpn_client_by_serial", return_value=vpn_container_device)
    edit_device = mocker.patch("smart_ems.SmartEMS.edit_device", return_value=True)

    result = await post_smart_ems_add_vpn_endpoint(
        "22006274",
        AddVpnEndpointRequest(name="Last endpoint", physicalIp="192.168.0.30"),
    )

    assert result["virtualIpHostPart"] == 3
    edit_device.assert_awaited_once()


@pytest.mark.asyncio
async def test_rejects_full_subnet_even_with_a_host_number_gap(vpn_container_device, mocker):
    vpn_container_device["virtualSubnetCidr"] = 30
    vpn_container_device["endpointDevices"] = [
        {"name": f"Endpoint {host_part}", "physicalIp": f"192.168.0.{host_part}", "virtualIpHostPart": host_part}
        for host_part in (1, 3, 4)
    ]
    mocker.patch("smart_ems.SmartEMS.get_vpn_client_by_serial", return_value=vpn_container_device)
    edit_device = mocker.patch("smart_ems.SmartEMS.edit_device", return_value=True)

    with pytest.raises(InvalidInputError) as exc:
        await post_smart_ems_add_vpn_endpoint(
            "22006274",
            AddVpnEndpointRequest(name="One more", physicalIp="192.168.0.30"),
        )

    assert exc.value.status_code == 409
    edit_device.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejects_endpoint_when_subnet_has_zero_capacity(vpn_container_device, mocker):
    vpn_container_device["virtualSubnetCidr"] = 32
    vpn_container_device["endpointDevices"] = []
    mocker.patch("smart_ems.SmartEMS.get_vpn_client_by_serial", return_value=vpn_container_device)
    edit_device = mocker.patch("smart_ems.SmartEMS.edit_device", return_value=True)

    with pytest.raises(InvalidInputError) as exc:
        await post_smart_ems_add_vpn_endpoint(
            "22006274",
            AddVpnEndpointRequest(name="One more", physicalIp="192.168.0.30"),
        )

    assert exc.value.status_code == 409
    edit_device.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejects_blank_endpoint_name(vpn_container_device, mocker):
    mocker.patch("smart_ems.SmartEMS.get_vpn_client_by_serial", return_value=vpn_container_device)
    edit_device = mocker.patch("smart_ems.SmartEMS.edit_device", return_value=True)

    with pytest.raises(InvalidInputError) as exc:
        await post_smart_ems_add_vpn_endpoint(
            "22006274",
            AddVpnEndpointRequest(name="   ", physicalIp="192.168.0.30"),
        )

    assert exc.value.status_code == 400
    edit_device.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejects_duplicate_endpoint_ip(vpn_container_device, mocker):
    mocker.patch("smart_ems.SmartEMS.get_vpn_client_by_serial", return_value=vpn_container_device)
    edit_device = mocker.patch("smart_ems.SmartEMS.edit_device", return_value=True)

    with pytest.raises(InvalidInputError) as exc:
        await post_smart_ems_add_vpn_endpoint(
            "22006274",
            AddVpnEndpointRequest(name="Existing", physicalIp="192.168.0.17"),
        )

    assert exc.value.status_code == 409
    assert exc.value.message["message"] == "Endpoint IP address is already registered in the SMART EMS VPN container."
    edit_device.assert_not_awaited()


@pytest.mark.asyncio
async def test_preserves_sems_409_edit_failure(vpn_container_device, mocker):
    mocker.patch("smart_ems.SmartEMS.get_vpn_client_by_serial", return_value=vpn_container_device)
    mocker.patch("smart_ems.SmartEMS.edit_device", side_effect=SEMSError("validation failed", 409))

    with pytest.raises(SEMSError) as exc:
        await post_smart_ems_add_vpn_endpoint(
            "22006274",
            AddVpnEndpointRequest(name="New endpoint", physicalIp="192.168.0.30"),
        )

    assert exc.value.status_code == 409
    assert "validation failed" in str(exc.value)


@pytest.mark.asyncio
async def test_rejects_device_without_vpn_endpoint_support(vpn_container_device, mocker):
    vpn_container_device["deviceType"] = {"communicationProcedure": "edgeGateway"}
    mocker.patch("smart_ems.SmartEMS.get_vpn_client_by_serial", return_value=vpn_container_device)

    with pytest.raises(UnmatchedDependency) as exc:
        await post_smart_ems_add_vpn_endpoint(
            "22006274",
            AddVpnEndpointRequest(name="New endpoint", physicalIp="192.168.0.30"),
        )

    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_falls_back_to_combined_gateway_device(vpn_container_device, mocker):
    vpn_container_device["deviceType"] = {"communicationProcedure": "edgeGatewayWithVpnContainerClient"}
    mocker.patch("smart_ems.SmartEMS.get_vpn_client_by_serial", side_effect=SEMSError("not found", 400))
    mocker.patch("smart_ems.SmartEMS.get_device_by_serial", return_value=vpn_container_device)
    edit_device = mocker.patch("smart_ems.SmartEMS.edit_device", return_value=True)

    result = await post_smart_ems_add_vpn_endpoint(
        "22006274",
        AddVpnEndpointRequest(name="New endpoint", physicalIp="192.168.0.30"),
    )

    assert result["physicalIp"] == "192.168.0.30"
    edit_device.assert_awaited_once()
