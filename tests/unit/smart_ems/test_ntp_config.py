import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from bootstrap.template_defaults import read_template_defaults
from routers.smart_ems.device_config.sections import SECTIONS
from routers.smart_ems.routes.get_smart_ems_config_ntp import get_smart_ems_config_ntp
from routers.smart_ems.routes.post_smart_ems_config_ntp import post_smart_ems_config_ntp
from routers.smart_ems.schemas import NtpConfig

DEFAULT_FALLBACK = read_template_defaults()["fallback_servers"]


@pytest.fixture
def mock_device_info():
    return json.loads(Path('mocks/mock_device_info.json').read_text())


def test_the_defaults_come_from_the_template():
    assert read_template_defaults()["ntp_server"] == ""
    assert DEFAULT_FALLBACK == "0.de.pool.ntp.org 1.de.pool.ntp.org 2.de.pool.ntp.org 3.de.pool.ntp.org"


@pytest.mark.asyncio
async def test_get_returns_the_template_defaults(mock_device_info, mocker):
    mock_device_info["variables"] = []
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    result = await get_smart_ems_config_ntp("test_device")

    assert result == NtpConfig(ntp_server="", fallback_servers=DEFAULT_FALLBACK)


@pytest.mark.asyncio
async def test_get_returns_the_device_variables(mock_device_info, mocker):
    mock_device_info["variables"] = [
        {"name": "ntp_server", "variableValue": "ntp.example.com"},
        {"name": "fallback_servers", "variableValue": "10.0.0.1 10.0.0.2"},
    ]
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    result = await get_smart_ems_config_ntp("test_device")

    assert result == NtpConfig(ntp_server="ntp.example.com", fallback_servers="10.0.0.1 10.0.0.2")


@pytest.mark.asyncio
async def test_get_survives_a_value_which_was_not_set_by_the_platform(mock_device_info, mocker):
    mock_device_info["variables"] = [{"name": "ntp_server", "variableValue": 'bad"host'}]
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)

    result = await get_smart_ems_config_ntp("test_device")

    assert result.ntp_server == 'bad"host'


@pytest.mark.asyncio
async def test_post_sets_the_variables(mock_device_info, mocker):
    mock_device_info["variables"] = [{"name": "other", "variableValue": "kept"}]
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)

    await post_smart_ems_config_ntp("test_device", NtpConfig(ntp_server="ntp.example.com",
                                                             fallback_servers="10.0.0.1  10.0.0.2"))

    body = mock_edit_device.call_args[0][1]
    assert body["reinstallConfig1"] is True
    assert body["variables"] == [
        {"name": "other", "variableValue": "kept"},
        {"name": "ntp_server", "variableValue": "ntp.example.com"},
        {"name": "fallback_servers", "variableValue": "10.0.0.1 10.0.0.2"},
    ]


@pytest.mark.asyncio
async def test_post_removes_variables_which_equal_the_template_default(mock_device_info, mocker):
    mock_device_info["variables"] = [
        {"name": "ntp_server", "variableValue": "ntp.example.com"},
        {"name": "fallback_servers", "variableValue": "10.0.0.1"},
    ]
    mocker.patch('smart_ems.SmartEMS.get_device_by_serial', return_value=mock_device_info)
    mock_edit_device = mocker.patch('smart_ems.SmartEMS.edit_device', return_value=True)

    # an empty fallback list stands for the default servers
    await post_smart_ems_config_ntp("test_device", NtpConfig(ntp_server="", fallback_servers=""))

    assert mock_edit_device.call_args[0][1]["variables"] == []


@pytest.mark.parametrize("values", [
    {"ntp_server": "ntp example"},
    {"ntp_server": 'a"b'},
    {"ntp_server": "-bad.example.com"},
    {"ntp_server": "a" * 300},
    {"fallback_servers": "ok.example.com bad,host"},
    {"fallback_servers": " ".join(f"h{i}.example.com" for i in range(5))},
])
def test_hosts_are_validated_because_they_are_rendered_into_the_device_config(values):
    with pytest.raises(ValidationError):
        NtpConfig(**values)


def test_section_stores_the_default_for_an_empty_fallback_list():
    normalized = SECTIONS["ntp"].normalize(NtpConfig(ntp_server=" ntp.example.com ", fallback_servers=""))

    assert normalized == {"ntp_server": "ntp.example.com", "fallback_servers": DEFAULT_FALLBACK}
