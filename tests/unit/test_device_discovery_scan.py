"""Device discovery: hub query, metadata from tags and failure reason."""
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from db.repos.device_discovery import DeviceDiscoverySettings
from exceptions import IoTBackendAPIError, SEMSError, ValidationError
from routers.devices import device_discovery as module

QUERY = "SELECT deviceId, tags FROM devices WHERE capabilities.iotEdge = true"


def _hub(monkeypatch, pages):
    requests = []

    async def post(url, responses, _json=None, headers=None, timeout=5):
        status, rows, token = pages[len(requests)]
        requests.append({"json": _json, "headers": headers})
        responses[url] = MagicMock(status_code=status, text="hub error", json=lambda: rows,
                                   headers={"x-ms-continuation": token} if token else {})

    monkeypatch.setattr(module, "post_async", post)
    monkeypatch.setattr(module, "get_iothub_auth_headers", lambda: {})
    return requests


def test_hub_query_selects_edge_devices_and_adds_the_tag_filter():
    assert module.build_hub_query(DeviceDiscoverySettings()) == QUERY
    filtered = DeviceDiscoverySettings(tag_filter_name="site", tag_filter_value="plant-1")
    assert module.build_hub_query(filtered) == QUERY + " AND tags.site = 'plant-1'"
    # An empty value must not remove the filter and select the whole hub.
    empty = DeviceDiscoverySettings(tag_filter_name="site", tag_filter_value="")
    assert module.build_hub_query(empty) == QUERY + " AND tags.site = ''"


async def test_hub_query_reads_every_page(monkeypatch):
    requests = _hub(monkeypatch, [
        (200, [{"deviceId": "1001", "tags": {"city": "Lyon"}}], "next"),
        (200, [{"deviceId": "1002"}, {"deviceId": "1003", "tags": None}], None),
    ])
    devices = await module.query_hub_edge_devices(DeviceDiscoverySettings())
    assert devices == {"1001": {"city": "Lyon"}, "1002": {}, "1003": {}}
    assert requests[0]["json"] == {"query": QUERY}
    assert requests[1]["headers"]["x-ms-continuation"] == "next"


async def test_hub_query_failure_is_an_error(monkeypatch):
    _hub(monkeypatch, [(503, [], None)])
    with pytest.raises(IoTBackendAPIError) as exc:
        await module.query_hub_edge_devices(DeviceDiscoverySettings())
    assert exc.value.status_code == 503


def test_metadata_takes_the_tag_then_the_default():
    metadata_map = [
        {"field": "city", "tag": "city", "default": "unknown"},
        {"field": "site", "tag": "site", "default": "none"},
        {"field": "owner", "tag": "owner", "default": None},
        {"field": "countryCode", "tag": None, "default": "XX"},
    ]
    tags = {"city": "Lyon", "nested": {"site": "plant-1"}}
    assert module.build_metadata(metadata_map, tags) == {"city": "Lyon", "site": "none", "countryCode": "XX"}
    assert module.build_metadata(metadata_map, {}) == {"city": "unknown", "site": "none", "countryCode": "XX"}


@pytest.mark.parametrize("error,reason", [
    (IoTBackendAPIError("hub", 503), ("hub", 503, "hub")),
    (SEMSError("x" * 1001, 502), ("sems", 502, "x" * 1000)),
    (ValidationError("'city' is required", 422), ("check", 422, "'city' is required")),
    (SQLAlchemyError("db"), ("database", None, "db")),
    (RuntimeError(), ("unknown", None, "RuntimeError: ")),
])
def test_failure_reason_follows_the_error_class(error, reason):
    assert module.classify_failure(error) == reason
