"""Global platform variables only reach devices that use the platform template."""
from constants import BOOTSTRAP_SEMS_TEMPLATE_NAME, CONFIG_TEST_DEVICE_SERIAL
from routers.platform_configuration import service
from smart_ems import SmartEMS


def _device(device_id, template=BOOTSTRAP_SEMS_TEMPLATE_NAME, device_type="Edge gateway", serial=None):
    return {
        "id": device_id,
        "serialNumber": serial or f"serial-{device_id}",
        "deviceType": {"name": device_type},
        "template": {"id": 1, "representation": template} if template else None,
    }


DEVICES = [_device(1), _device(2, template="other-template"), _device(3, template=None), _device(4)]


async def test_variables_are_only_pushed_to_platform_template_devices(monkeypatch):
    calls = []

    async def _device_list():
        return DEVICES

    async def _batch(action, name, ids, extra=None):
        calls.append((action, name, ids, extra))

    monkeypatch.setattr(SmartEMS, "get_device_list", _device_list)
    monkeypatch.setattr(SmartEMS, "_batch_variable_call", _batch)

    await SmartEMS.set_variable_for_all_devices("sems_device_url", "https://sems")
    await SmartEMS.delete_variable_for_all_devices("sems_certificate")

    assert calls == [
        ("add", "sems_device_url", [1, 4], {"variableValue": "https://sems"}),
        ("delete", "sems_certificate", [1, 4], None),
    ]


async def test_apply_pushes_all_variables_and_removes_blank_ones(monkeypatch):
    captured = {}

    async def _apply(variables, delete=None):
        captured.update(variables=variables, delete=delete)
        return 2

    monkeypatch.setattr(SmartEMS, "apply_variables_to_platform_devices", _apply)

    result = await service.apply_platform_variables({"sems_device_url": "https://sems", "sems_certificate": ""}, False)

    assert result == {"devices": 2, "variables": 3}
    assert captured == {
        "variables": {"sems_device_url": "https://sems", "azure_iot_edge_enabled": "false"},
        "delete": ["sems_certificate"],
    }


async def test_sems_compliance_counts_devices_per_type(monkeypatch):
    async def _all_devices():
        return DEVICES + [
            _device(5, device_type="Router", template=None),
            _device(6, serial=CONFIG_TEST_DEVICE_SERIAL),
        ]

    monkeypatch.setattr(SmartEMS, "get_all_devices", _all_devices)

    assert await service.get_sems_compliance() == {
        "template_name": BOOTSTRAP_SEMS_TEMPLATE_NAME,
        "total": 5,
        "with_template": 2,
        "without_template": 3,
        "device_types": [
            {"name": "Edge gateway", "total": 4, "with_template": 2, "without_template": 2},
            {"name": "Router", "total": 1, "with_template": 0, "without_template": 1},
        ],
    }
