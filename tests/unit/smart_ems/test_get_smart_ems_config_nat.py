import pytest
import json
from pathlib import Path

from constants import BOOTSTRAP_SEMS_TEMPLATE_NAME
from exceptions import UnmatchedDependency
from routers.smart_ems.routes.get_smart_ems_config_nat import get_smart_ems_config_nat
from routers.smart_ems.schemas import NatRule


@pytest.fixture
def mock_device_info():
    mock_device_info = json.loads(
        Path('mocks/mock_device_info.json').read_text())
    yield mock_device_info
    mock_device_info = "Torn down - invalid value"


@pytest.mark.asyncio
async def test_get_smart_ems_config_nat(mock_device_info, mocker):
    mock_device_info["variables"] = [
        {
            "name": "nat_machine_1",
            "variableValue": "machine1"
        },
        {
            "name": "nat_machine_1_lan2",
            "variableValue": "192.168.178.201"
        },
        {
            "name": "nat_machine_1_lan3",
            "variableValue": "172.22.220.100"
        },
        {
            "name": "nat_machine_2",
            "variableValue": "machine2"
        },
        {
            "name": "nat_machine_2_lan2",
            "variableValue": "192.168.178.202"
        },
        {
            "name": "nat_machine_2_lan3",
            "variableValue": "172.22.220.101"
        },
        {
            "name": "nat_enabled",
            "variableValue": "true"
        }
    ]

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial',
                 return_value=mock_device_info)

    result = await get_smart_ems_config_nat("test_device")

    assert result.nat_enabled
    assert result.get_nat_rules() == [
        NatRule(name="machine1", extIp="192.168.178.201", intIp="172.22.220.100"),
        NatRule(name="machine2", extIp="192.168.178.202", intIp="172.22.220.101")
    ]


@pytest.mark.asyncio
async def test_get_smart_ems_config_nat_sems_disabled(mock_device_info, mocker):
    mock_device_info["enabled"] = False

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial',
                 return_value=mock_device_info)

    with pytest.raises(UnmatchedDependency) as excinfo:
        await get_smart_ems_config_nat("test_device")

    assert str(
        excinfo.value) == "the device needs to be enabled in smart-ems for this function"
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_get_smart_ems_config_nat_template_unsupported(mock_device_info, mocker):
    mock_device_info["template"]["representation"] = "unsupported version"

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial',
                 return_value=mock_device_info)

    with pytest.raises(UnmatchedDependency) as excinfo:
        await get_smart_ems_config_nat("test_device")

    expected_message = (f"this function is only supported by devices using the <{BOOTSTRAP_SEMS_TEMPLATE_NAME}>"
                        f" template. Currently <unsupported version> is in use")
    assert str(excinfo.value) == expected_message
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_get_smart_ems_config_nat_reads_the_nat_rules_variable(mock_device_info, mocker):
    mock_device_info["variables"] = [{
        "name": "nat_rules",
        "variableValue": json.dumps({
            "machine1": {"from": "lan1", "to": "lan2", "external_ip": "192.168.2.20",
                         "internal_ip": "192.168.178.5", "mode": "snat"},
            "machine2": {"from": "lan2", "to": "lan3", "external_ip": "192.168.178.202",
                         "internal_ip": "172.22.220.101"},
        }),
    }]
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    result = await get_smart_ems_config_nat("test_device")

    assert result.nat_enabled
    assert result.get_nat_rules() == [
        NatRule(name="machine1", extIp="192.168.2.20", intIp="192.168.178.5",
                fromInterface="lan1", toInterface="lan2", mode="snat"),
        NatRule(name="machine2", extIp="192.168.178.202", intIp="172.22.220.101"),
    ]


@pytest.mark.asyncio
async def test_get_smart_ems_config_nat_new_variable_wins_over_the_former_ones(mock_device_info, mocker):
    mock_device_info["variables"] = [
        {"name": "nat_enabled", "variableValue": "true"},
        {"name": "nat_machine_1", "variableValue": "old"},
        {"name": "nat_machine_1_lan2", "variableValue": "192.168.178.201"},
        {"name": "nat_machine_1_lan3", "variableValue": "172.22.220.100"},
        {"name": "nat_rules", "variableValue": "{}"},
    ]
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    result = await get_smart_ems_config_nat("test_device")

    assert not result.nat_enabled
    assert result.get_nat_rules() == []
