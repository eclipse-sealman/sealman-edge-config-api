"""Device discovery: finds the IoT Edge devices of the IoT Hub that Sealman does not have and registers them."""
import logging

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from async_requests import post_async
from constants import DEVICE_DISCOVERY_BATCH_SIZE, IOT_HUB_NAME
from db.repos.base_deployment import BaseDeploymentRepository
from db.repos.device import DeviceRepository
from db.repos.device_discovery import DeviceDiscoveryRepository, DeviceDiscoverySettings
from db.repos.device_template import DeviceTemplateRepository
from db.repos.device_type import DeviceTypeRepository
from db.repos.platform_functions import PlatformFunctionsRepository
from db.session import AsyncSessionLocal, get_repository
from exceptions import APIError, IoTBackendAPIError, SEMSError
from field_validation import validate_value
from helper import get_iothub_auth_headers
from routers.devices.routes.create_device import create_device
from routers.platform_configuration.readiness import missing_required_variables
from smart_ems import SmartEMS

logger = logging.getLogger("EdgeConfigAPI")

ERROR_TEXT_MAX_LENGTH = 1000
DISCOVERY_LOCK_KEY = "device-discovery-scan"


def build_hub_query(settings: DeviceDiscoverySettings) -> str:
    query = "SELECT deviceId, tags FROM devices WHERE capabilities.iotEdge = true"
    # Not a truth test: an empty value must not remove the filter and select the whole hub.
    if settings.tag_filter_name is not None and settings.tag_filter_value is not None:
        query += f" AND tags.{settings.tag_filter_name} = '{settings.tag_filter_value}'"
    return query


async def query_hub_edge_devices(settings: DeviceDiscoverySettings) -> dict[str, dict]:
    """Device id -> top-level twin tags. Raises if a page fails, so the caller never gets a partial result."""
    url = f"https://{IOT_HUB_NAME}/devices/query?api-version=2021-04-12"
    query = build_hub_query(settings)
    devices = {}
    continuation_token = None
    has_more_pages = True

    while has_more_pages:
        responses = {}
        headers = {
            **get_iothub_auth_headers(),
            "Content-Type": "application/json",
            "x-ms-max-item-count": "2000",
        }
        if continuation_token:
            headers["x-ms-continuation"] = continuation_token

        await post_async(url, responses, headers=headers, _json={"query": query}, timeout=15)
        resp = responses[url]
        if resp.status_code != 200:
            raise IoTBackendAPIError(f"could not retrieve any device from iot-hub: {resp.text}", resp.status_code)

        for device in resp.json():
            devices[device["deviceId"]] = device.get("tags") or {}

        continuation_token = resp.headers.get("x-ms-continuation")
        has_more_pages = continuation_token is not None

    return devices


def build_metadata(fields: dict, tags: dict) -> dict:
    """Takes the tags that have the name of a field and a value that the field accepts."""
    metadata = {}
    for key, definition in fields.items():
        value = tags.get(key)
        # Scalars only: an object such as {"$file": ...} would pass a file field and then fail the creation.
        if definition.get("type") == "list" or not isinstance(value, (str, int, float, bool)):
            continue
        if isinstance(value, str) and not value.strip():
            continue
        try:
            validate_value(key, value, definition)
        except ValueError:
            continue
        metadata[key] = value
    return metadata


def classify_failure(error: Exception) -> tuple[str, int | None, str]:
    """Returns the failed step, the error code and the error text."""
    error_text = str(error)[:ERROR_TEXT_MAX_LENGTH]
    if isinstance(error, IoTBackendAPIError):
        return "hub", error.status_code, error_text
    if isinstance(error, SEMSError):
        return "sems", error.status_code, error_text
    if isinstance(error, APIError):
        return "check", error.status_code, error_text
    if isinstance(error, SQLAlchemyError):
        # The driver error, because the text of the SQLAlchemy error includes the SQL and its parameters.
        return "database", None, str(getattr(error, "orig", None) or error)[:ERROR_TEXT_MAX_LENGTH]
    return "unknown", None, f"{type(error).__name__}: {error}"[:ERROR_TEXT_MAX_LENGTH]


async def run_discovery_scan(session: AsyncSession) -> int:
    """Runs one scan and returns the number of devices that it registered."""
    discovery = get_repository(DeviceDiscoveryRepository)(session)
    functions_repo = get_repository(PlatformFunctionsRepository)(session)
    device_repo = get_repository(DeviceRepository)(session)
    template_repo = get_repository(DeviceTemplateRepository)(session)
    base_deployment_repo = get_repository(BaseDeploymentRepository)(session)
    device_type_repo = get_repository(DeviceTypeRepository)(session)

    settings = await discovery.get_settings()
    functions = await functions_repo.get_functions()
    if not settings.enabled or not functions.azure_iot_edge_enabled:
        return 0
    missing = missing_required_variables(
        await template_repo.get_template_variables(), functions.azure_iot_edge_enabled, functions.azure_dps_enabled
    )
    if missing:
        logger.info(f"Device discovery skipped: missing device settings: {', '.join(missing)}")
        return 0
    if not SmartEMS.init_done():
        logger.info("Device discovery skipped: no Smart-EMS login")
        return 0

    device_type = await device_type_repo.get_device_type(settings.device_type_id)
    if device_type is None:
        logger.warning(f"Device discovery skipped: device type {settings.device_type_id} not found")
        return 0

    hub = await query_hub_edge_devices(settings)
    await discovery.sync_discovered(list(hub))

    registered = 0
    for device_id in await discovery.list_pending(settings.attempt_limit, DEVICE_DISCOVERY_BATCH_SIZE):
        body = {
            "authType": "sas",
            "meta": build_metadata(device_type["fields"], hub[device_id]),
            "type_id": settings.device_type_id,
        }
        try:
            await create_device(
                device_id, body, device_repo, template_repo, functions_repo, base_deployment_repo,
                refresh_cache=False, require_hub_device=True, enforce_required_fields=False,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout):
            # No connection to the hub or SEMS is not the fault of the device: stop the scan, count no attempt.
            await session.rollback()
            raise
        except Exception as error:
            # A database error aborts the transaction and a failed check can leave a row lock open.
            await session.rollback()
            failed_step, error_code, error_text = classify_failure(error)
            await discovery.mark_failed(device_id, failed_step, error_code, error_text)
            logger.warning(f"Device discovery failed to register device {device_id} ({failed_step}): {error_text}")
        else:
            await discovery.mark_registered(device_id)
            logger.info(f"Device discovery registered device {device_id}")
            registered += 1
    return registered


async def run_device_discovery() -> None:
    """Runs one scan, or none if another API process runs one now."""
    # The open transaction of this session holds the lock. No repository uses the session, so no commit releases it.
    async with AsyncSessionLocal() as lock_session:
        locked = await lock_session.scalar(
            select(func.pg_try_advisory_xact_lock(func.hashtextextended(DISCOVERY_LOCK_KEY, 0))))
        if not locked:
            logger.info("Device discovery scan skipped: another process runs it")
            return
        async with AsyncSessionLocal() as session:
            await run_discovery_scan(session)
