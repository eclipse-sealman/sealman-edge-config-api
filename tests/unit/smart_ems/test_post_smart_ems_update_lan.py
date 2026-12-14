import json
from pathlib import Path

import pytest

from exceptions import InvalidInputError, SEMSError
from routers.smart_ems.routes.post_smart_ems_update_lan import post_smart_ems_update_lan
from routers.smart_ems.schemas import LanInterface, SemsUpdateLan


@pytest.fixture
def mock_device_info():
    return json.loads(Path('mocks/mock_device_info.json').read_text())


async def update_lan(mock_device_info, mocker, request):
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)
    await post_smart_ems_update_lan("test_device", request)
    return {v["name"]: v["variableValue"] for v in mock_edit_device.call_args[0][1]["variables"]}


@pytest.mark.asyncio
async def test_lan1_static(mock_device_info, mocker):
    mock_device_info["variables"] = [{"name": "dhcp_lan_1", "variableValue": "true"}]

    variables = await update_lan(mock_device_info, mocker, SemsUpdateLan(
        lan1=LanInterface(dhcp=False, ip="10.1.1.1", subnet="16", gw="10.1.1.254", dns="10.1.1.253")))

    assert variables == {"ip_lan_1": "10.1.1.1", "subnet_lan_1": "16", "gw_lan_1": "10.1.1.254",
                         "dns_lan_1": "10.1.1.253"}


@pytest.mark.asyncio
async def test_lan1_dhcp(mock_device_info, mocker):
    mock_device_info["variables"] = [{"name": "ip_lan_1", "variableValue": "10.1.1.1"},
                                     {"name": "subnet_lan_1", "variableValue": "16"}]

    variables = await update_lan(mock_device_info, mocker, SemsUpdateLan(lan1=LanInterface(dhcp=True)))

    assert variables == {"dhcp_lan_1": "true"}


@pytest.mark.asyncio
async def test_lan2_and_lan3_are_written_as_before(mock_device_info, mocker):
    mock_device_info["variables"] = []

    variables = await update_lan(mock_device_info, mocker, SemsUpdateLan(
        lan2=LanInterface(dhcp=True), lan3=LanInterface(dhcp=False, ip="172.22.220.1", subnet="24")))

    assert variables == {"ip_lan_3": "172.22.220.1", "subnet_lan_3": "24"}


@pytest.mark.asyncio
async def test_static_lan1_needs_an_address(mock_device_info, mocker):
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    with pytest.raises(InvalidInputError):
        await post_smart_ems_update_lan("test_device", SemsUpdateLan(lan1=LanInterface(dhcp=False)))


@pytest.mark.asyncio
async def test_eg800_has_no_lan3(mock_device_info, mocker):
    mock_device_info["hardwareVersion"] = "EG800"
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    with pytest.raises(SEMSError) as excinfo:
        await post_smart_ems_update_lan("test_device", SemsUpdateLan(lan3=LanInterface(dhcp=True)))

    assert str(excinfo.value) == "interface lan3 is not available on this device (available: lan1, lan2)"
