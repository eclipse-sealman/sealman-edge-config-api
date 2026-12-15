import json
from pathlib import Path
import pytest
from constants import BOOTSTRAP_SEMS_TEMPLATE_NAME
from routers.smart_ems.routes.post_smart_ems_config_nat import post_smart_ems_config_nat
from exceptions import SEMSError, UnmatchedDependency
from routers.smart_ems.schemas import NatConfig, NatRule


@pytest.fixture
def mock_device_info():
    mock_device_info = json.loads(
        Path('mocks/mock_device_info.json').read_text())
    yield mock_device_info
    mock_device_info = "Torn down - invalid value"


@pytest.mark.asyncio
async def test_post_smart_ems_config(mock_device_info, mocker):
    mock_device_info["variables"] = []

    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[
            NatRule(name="machine1", extIp="192.168.178.201",
                    intIp="172.22.220.100"),
            NatRule(name="machine2", extIp="192.168.178.202",
                    intIp="172.22.220.101")
        ]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)
    
    await post_smart_ems_config_nat("test_device", mock_config)

    print(mock_edit_device)
    # Capture the body argument passed to SmartEMS.edit_device
    body = mock_edit_device.call_args[0][1]

    expected_variables = [
        {"name": "nat_rules", "variableValue": json.dumps({
            "machine1": {"from": "lan2", "to": "lan3", "external_ip": "192.168.178.201",
                         "internal_ip": "172.22.220.100", "mode": "both"},
            "machine2": {"from": "lan2", "to": "lan3", "external_ip": "192.168.178.202",
                         "internal_ip": "172.22.220.101", "mode": "both"},
        })},
    ]

    assert body["variables"] == expected_variables


@pytest.mark.asyncio
async def test_post_smart_ems_config_any_direction(mock_device_info, mocker):
    mock_device_info["variables"] = []

    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[
            NatRule(name="lan1_to_lan2", extIp="192.168.178.201", intIp="192.168.2.20",
                    fromInterface="lan2", toInterface="lan1", mode="dnat"),
            NatRule(name="lan3_to_lan1", extIp="192.168.2.30", intIp="172.22.220.100",
                    fromInterface="lan1", toInterface="lan3", mode="snat"),
        ]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)

    await post_smart_ems_config_nat("test_device", mock_config)

    body = mock_edit_device.call_args[0][1]
    variables = {v["name"]: v["variableValue"] for v in body["variables"]}

    assert json.loads(variables["nat_rules"]) == {
        "lan1_to_lan2": {"from": "lan2", "to": "lan1", "external_ip": "192.168.178.201",
                         "internal_ip": "192.168.2.20", "mode": "dnat"},
        "lan3_to_lan1": {"from": "lan1", "to": "lan3", "external_ip": "192.168.2.30",
                         "internal_ip": "172.22.220.100", "mode": "snat"},
    }


@pytest.mark.asyncio
async def test_post_smart_ems_config_remove_extra(mock_device_info, mocker):
    mock_device_info["variables"] = [
        {"name": "nat_machine_1", "variableValue": "machine1"},
        {"name": "nat_machine_1_lan2", "variableValue": "192.168.178.201"},
        {"name": "nat_machine_1_lan3", "variableValue": "172.22.220.100"},
        {"name": "nat_machine_2", "variableValue": "machine2"},
        {"name": "nat_machine_2_lan2", "variableValue": "192.168.178.202"},
        {"name": "nat_machine_2_lan3", "variableValue": "172.22.220.101"},
        {"name": "nat_enabled", "variableValue": "true"}
    ]

    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[
            NatRule(name="machine1", extIp="192.168.178.201",
                    intIp="172.22.220.100")
        ]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)

    await post_smart_ems_config_nat("test_device", mock_config)

    # Capture the body argument passed to SmartEMS.edit_device
    body = mock_edit_device.call_args[0][1]

    # the former variables are gone, the rule is in the new one
    assert [v["name"] for v in body["variables"]] == ["nat_rules"]
    assert json.loads(body["variables"][0]["variableValue"]) == {
        "machine1": {"from": "lan2", "to": "lan3", "external_ip": "192.168.178.201",
                     "internal_ip": "172.22.220.100", "mode": "both"},
    }


@pytest.mark.asyncio
async def test_post_smart_ems_config_without_rules_removes_the_variable(mock_device_info, mocker):
    mock_device_info["variables"] = [
        {"name": "nat_rules", "variableValue": "{}"},
        {"name": "nat_enabled", "variableValue": "true"},
    ]

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)

    await post_smart_ems_config_nat("test_device", NatConfig(nat_enabled=False, nat_rules=[]))

    assert mock_edit_device.call_args[0][1]["variables"] == []


@pytest.mark.asyncio
async def test_post_smart_ems_config_out_of_subnet_range(mock_device_info, mocker):
    mock_device_info["variables"] = [
        {"name": "subnet_lan_3", "variableValue": "23"},
        {"name": "ip_lan_3", "variableValue": "172.22.220.164"}
    ]

    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[
            NatRule(name="machine1", extIp="192.168.178.201",
                    intIp="172.22.230.100")
        ]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    with pytest.raises(SEMSError) as excinfo:
        await post_smart_ems_config_nat("test_device", mock_config)

    expected_message = (
        "NAT ip address 172.22.230.100 out of range for specified lan3 address 172.22.220.164 and subnet 23")
    assert str(excinfo.value) == expected_message
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_post_smart_ems_config_same_ext_and_int_ip(mock_device_info, mocker):
    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[
            NatRule(name="machine1", extIp="172.22.220.100",
                    intIp="172.22.220.100")
        ]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    with pytest.raises(SEMSError) as excinfo:
        await post_smart_ems_config_nat("test_device", mock_config)

    expected_message = ("ExtIp and IntIp cannot be the same")
    assert str(excinfo.value) == expected_message
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_post_smart_ems_config_repeat_extIp(mock_device_info, mocker):
    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[
            NatRule(name="machine1", extIp="192.168.178.201",
                    intIp="172.22.220.100"),
            NatRule(name="machine2", extIp="192.168.178.201",
                    intIp="172.22.220.101")
        ]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    with pytest.raises(SEMSError) as excinfo:
        await post_smart_ems_config_nat("test_device", mock_config)

    expected_message = (
        "No repeat extIp or intIp between nat rules allowed")
    assert str(excinfo.value) == expected_message
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_post_smart_ems_config_has_no_rule_limit(mock_device_info, mocker):
    mock_device_info["variables"] = []
    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[
            NatRule(name=f"machine{i}", extIp=f"192.168.178.{i}", intIp=f"172.22.220.{i}")
            for i in range(1, 31)
        ]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)

    await post_smart_ems_config_nat("test_device", mock_config)

    variables = {v["name"]: v["variableValue"] for v in mock_edit_device.call_args[0][1]["variables"]}
    assert len(json.loads(variables["nat_rules"])) == 30


@pytest.mark.asyncio
async def test_post_smart_ems_config_same_interface(mock_device_info, mocker):
    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[NatRule(name="machine1", extIp="192.168.178.201", intIp="192.168.178.5",
                           fromInterface="lan2", toInterface="lan2")]
    )
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    with pytest.raises(SEMSError) as excinfo:
        await post_smart_ems_config_nat("test_device", mock_config)

    assert str(excinfo.value) == "fromInterface and toInterface of a NAT rule must be different"


@pytest.mark.asyncio
async def test_post_smart_ems_config_int_ip_must_be_in_the_network_of_the_target_interface(mock_device_info, mocker):
    # lan1 has the template default 192.168.2.1/24
    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[NatRule(name="machine1", extIp="192.168.178.201", intIp="10.0.0.5",
                           fromInterface="lan2", toInterface="lan1")]
    )
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    with pytest.raises(SEMSError) as excinfo:
        await post_smart_ems_config_nat("test_device", mock_config)

    assert str(excinfo.value) == ("NAT ip address 10.0.0.5 out of range for specified lan1 address 192.168.2.1 "
                                  "and subnet 24")


@pytest.mark.asyncio
async def test_post_smart_ems_config_eg800_has_no_lan3(mock_device_info, mocker):
    mock_device_info["hardwareVersion"] = "EG800"
    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[NatRule(name="machine1", extIp="192.168.178.201", intIp="172.22.220.100")]  # lan2 -> lan3
    )
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    with pytest.raises(SEMSError) as excinfo:
        await post_smart_ems_config_nat("test_device", mock_config)

    assert str(excinfo.value) == "interface lan3 is not available on this device (available: lan1, lan2)"
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_post_smart_ems_config_nat_disable_nat(mock_device_info, mocker):
    mock_device_info["variables"] = [
        {"name": "nat_machine_1", "variableValue": "machine1"},
        {"name": "nat_machine_1_lan2", "variableValue": "192.168.178.201"},
        {"name": "nat_machine_1_lan3", "variableValue": "172.22.220.100"},
        {"name": "nat_enabled", "variableValue": "true"},
        # Extra variable containing "nat_machine" not to be matched by the regex
        {"name": "other_nat_machine_setting", "variableValue": "test"}
    ]

    mock_config = NatConfig(
        nat_enabled=False,
        # No nat rules should be present in the variables of the request
        nat_rules=[
            NatRule(name="machine1", extIp="192.168.178.201",
                    intIp="172.22.220.100")
        ]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)

    await post_smart_ems_config_nat("test_device", mock_config)

    # Capture the body argument passed to SmartEMS.edit_device
    body = mock_edit_device.call_args[0][1]

    expected_variables = [
        {"name": "other_nat_machine_setting", "variableValue": "test"}]

    assert body["variables"] == expected_variables
            

@pytest.mark.asyncio
async def test_post_smart_ems_config_no_rules(mock_device_info, mocker):
    mock_device_info["variables"] = [
        {"name": "nat_machine_1", "variableValue": "machine1"},
        {"name": "nat_machine_1_lan2", "variableValue": "192.168.178.201"},
        {"name": "nat_machine_1_lan3", "variableValue": "172.22.220.100"},
        {"name": "nat_enabled", "variableValue": "true"}
    ]

    mock_config = NatConfig(
        nat_enabled=False,
        # Config body with no nat rules is still valid
        nat_rules=[]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)

    await post_smart_ems_config_nat("test_device", mock_config)

    # Capture the body argument passed to SmartEMS.edit_device
    body = mock_edit_device.call_args[0][1]

    expected_variables = []

    assert body["variables"] == expected_variables


@pytest.mark.asyncio
async def test_get_smart_ems_config_nat_sems_disabled(mock_device_info, mocker):
    mock_device_info["enabled"] = False

    mock_config = NatConfig(
        nat_enabled=False,
        nat_rules=[]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    with pytest.raises(UnmatchedDependency) as excinfo:
        await post_smart_ems_config_nat("test_device", mock_config)

    assert str(
        excinfo.value) == "the device needs to be enabled in smart-ems for this function"
    assert excinfo.value.status_code == 400

    mock_device_info["enabled"] = True


@pytest.mark.asyncio
async def test_post_smart_ems_config_nat_error(mock_device_info, mocker):
    mock_config = NatConfig(
        nat_enabled=False,
        nat_rules=[]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mocker.patch('smart_ems.SmartEMS.edit_device', return_value=False)

    with pytest.raises(SEMSError) as excinfo:
        await post_smart_ems_config_nat("test_device", mock_config)

    assert str(excinfo.value) == "could not update device test_device"
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_post_smart_ems_config_nat_unsupported_template(mock_device_info, mocker):
    mock_device_info["template"]["representation"] = "unsupported_template"

    mock_config = NatConfig(
        nat_enabled=False,
        nat_rules=[]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value = mock_device_info)

    with pytest.raises(UnmatchedDependency) as excinfo:
        await post_smart_ems_config_nat("test_device", mock_config)

    expected_message = (f"this function is only supported by devices using the <{BOOTSTRAP_SEMS_TEMPLATE_NAME}>"
                        f" template. Currently <unsupported_template> is in use")
    assert str(excinfo.value) == expected_message
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_update_nat_config_should_reinstall_config(mock_device_info, mocker):
    mock_config = NatConfig(
        nat_enabled=True,
        nat_rules=[
            NatRule(name="machine1", extIp="192.168.178.201",
                    intIp="172.22.220.100"),
        ]
    )

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value = mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value = True)

    await post_smart_ems_config_nat("test_device", mock_config)

    assert mock_edit_device.call_args[0][1]["reinstallConfig1"]