import pytest
import json
from pathlib import Path

from exceptions import SEMSError
from routers.smart_ems.routes.post_smart_ems_config_portforwarding import (
    post_smart_ems_config_portforwarding
)
from routers.smart_ems.schemas import PortForwardingConfig, PortForwardingRule


@pytest.fixture
def mock_device_info():
    mock_device_info = json.loads(
        Path('mocks/mock_device_info.json').read_text())
    yield mock_device_info
    mock_device_info = "Torn down - invalid value"


@pytest.mark.asyncio
async def test_post_smart_ems_config_portforwarding_success(mock_device_info, mocker):
    mock_device_info["variables"] = []

    mock_config = PortForwardingConfig(
        rules=[
            PortForwardingRule(
                name="rule1",
                interface="lan1",
                srcPort=8080,
                destAddr="192.168.1.10",
                destPort=80
            )
        ]
    )

    mocker.patch(
        'smart_ems.SmartEMS.get_device_by_serial',
        return_value=mock_device_info
    )

    mock_edit_device = mocker.patch(
        'smart_ems.SmartEMS.edit_device',
        return_value=True
    )

    await post_smart_ems_config_portforwarding("test_device", mock_config)

    body = mock_edit_device.call_args[0][1]

    assert body["reinstallConfig1"] is True
    assert [v["name"] for v in body["variables"]] == ["port_forwards"]
    assert json.loads(body["variables"][0]["variableValue"]) == {
        "rule1": {"from": "lan1", "protocol": "tcp", "src_port": 8080, "dest_addr": "192.168.1.10", "dest_port": 80},
    }


@pytest.mark.asyncio
async def test_post_smart_ems_config_portforwarding_replaces_the_former_variables(mock_device_info, mocker):
    mock_device_info["variables"] = [
        {"name": "pfwd_name_1", "variableValue": "old"},
        {"name": "pfwd_value_1", "variableValue": "iifname lan2 tcp dport 1 dnat to 192.168.1.10:1"},
        {"name": "other", "variableValue": "kept"},
    ]
    mock_config = PortForwardingConfig(rules=[
        PortForwardingRule(name="rule1", interface="lan3", protocol="both", srcPort=53, destAddr="192.168.2.5",
                           destPort=5353),
    ])
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)

    await post_smart_ems_config_portforwarding("test_device", mock_config)

    variables = {v["name"]: v["variableValue"] for v in mock_edit_device.call_args[0][1]["variables"]}
    assert set(variables) == {"other", "port_forwards"}
    assert json.loads(variables["port_forwards"]) == {
        "rule1": {"from": "lan3", "protocol": "both", "src_port": 53, "dest_addr": "192.168.2.5", "dest_port": 5353},
    }


@pytest.mark.asyncio
async def test_post_smart_ems_config_portforwarding_eg800_has_no_lan3(mock_device_info, mocker):
    mock_device_info["hardwareVersion"] = "EG800"
    mock_config = PortForwardingConfig(rules=[
        PortForwardingRule(name="rule1", interface="lan3", srcPort=8080, destAddr="192.168.1.10", destPort=80),
    ])
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    with pytest.raises(SEMSError) as excinfo:
        await post_smart_ems_config_portforwarding("test_device", mock_config)

    assert str(excinfo.value) == "interface lan3 is not available on this device (available: lan1, lan2)"


@pytest.mark.asyncio
async def test_post_smart_ems_config_portforwarding_duplicate_name(mock_device_info, mocker):

    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    mock_config = PortForwardingConfig(
        rules=[
            PortForwardingRule(
                name="rule1",
                interface="lan1",
                srcPort=8080,
                destAddr="192.168.1.10",
                destPort=80
            ),
            PortForwardingRule(
                name="rule1",
                interface="lan2",
                srcPort=8081,
                destAddr="192.168.1.11",
                destPort=81
            )
        ]
    )

    with pytest.raises(SEMSError):
        await post_smart_ems_config_portforwarding("test_device", mock_config)


@pytest.mark.asyncio
async def test_post_smart_ems_config_portforwarding_same_port_twice(mock_device_info, mocker):
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_config = PortForwardingConfig(rules=[
        PortForwardingRule(name="a", interface="lan1", protocol="tcp", srcPort=53, destAddr="192.168.1.10", destPort=53),
        PortForwardingRule(name="b", interface="lan1", protocol="both", srcPort=53, destAddr="192.168.1.11",
                           destPort=53),
    ])

    with pytest.raises(SEMSError) as excinfo:
        await post_smart_ems_config_portforwarding("test_device", mock_config)

    assert str(excinfo.value) == "duplicate port forwarding for interface lan1 and port 53"


@pytest.mark.asyncio
async def test_post_smart_ems_config_portforwarding_tcp_and_udp_may_share_a_port(mock_device_info, mocker):
    mock_device_info["variables"] = []
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)
    mock_config = PortForwardingConfig(rules=[
        PortForwardingRule(name="a", interface="lan1", protocol="tcp", srcPort=53, destAddr="192.168.1.10", destPort=53),
        PortForwardingRule(name="b", interface="lan1", protocol="udp", srcPort=53, destAddr="192.168.1.11", destPort=53),
    ])

    await post_smart_ems_config_portforwarding("test_device", mock_config)

    assert mock_edit_device.called


@pytest.mark.asyncio
async def test_post_smart_ems_config_portforwarding_has_no_rule_limit(mock_device_info, mocker):
    mock_device_info["variables"] = []
    mock_config = PortForwardingConfig(
        rules=[
            PortForwardingRule(
                name=f"rule{i}",
                interface="lan1",
                srcPort=8000 + i,
                destAddr="192.168.1.10",
                destPort=80
            )
            for i in range(40)
        ]
    )
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)

    await post_smart_ems_config_portforwarding("test_device", mock_config)

    variables = {v["name"]: v["variableValue"] for v in mock_edit_device.call_args[0][1]["variables"]}
    assert len(json.loads(variables["port_forwards"])) == 40


@pytest.mark.asyncio
async def test_post_smart_ems_config_portforwarding_edit_failure(mock_device_info, mocker):
    mock_config = PortForwardingConfig(rules=[])

    mocker.patch(
        'smart_ems.SmartEMS.get_device_by_serial',
        return_value=mock_device_info
    )

    mocker.patch(
        'smart_ems.SmartEMS.edit_device',
        return_value=False
    )

    with pytest.raises(SEMSError):
        await post_smart_ems_config_portforwarding("test_device", mock_config)
