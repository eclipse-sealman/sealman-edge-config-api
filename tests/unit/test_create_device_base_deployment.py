from unittest.mock import AsyncMock, MagicMock

import pytest

from exceptions import IoTBackendAPIError
from routers.devices.routes import create_device as module


def _repos(stored=None):
    template_repo = MagicMock()
    template_repo.get_template_variables = AsyncMock(return_value={})
    base_repo = MagicMock()
    base_repo.get = AsyncMock(return_value=stored)
    return template_repo, base_repo


def _fake_post(status_code, captured):
    async def post(url, responses, _json=None, headers=None, timeout=5):
        captured.update(url=url, json=_json, headers=headers)
        responses[url] = MagicMock(status_code=status_code, text="boom")

    return post


async def test_applies_manifest_content_directly_to_device(monkeypatch):
    captured = {}
    monkeypatch.setattr(module, "post_async", _fake_post(204, captured))
    template_repo, base_repo = _repos()

    await module.apply_base_deployment("dev-1", {"Authorization": "x"}, template_repo, base_repo)

    assert "/devices/dev-1/applyConfigurationContent?" in captured["url"]
    modules_content = captured["json"]["modulesContent"]
    assert "$edgeAgent" in modules_content and "$edgeHub" in modules_content
    assert modules_content["$edgeAgent"]["properties.desired"]["modules"]
    assert captured["headers"] == {"Authorization": "x"}


async def test_hub_error_is_raised(monkeypatch):
    monkeypatch.setattr(module, "post_async", _fake_post(500, {}))
    template_repo, base_repo = _repos()

    with pytest.raises(IoTBackendAPIError):
        await module.apply_base_deployment("dev-1", {}, template_repo, base_repo)
