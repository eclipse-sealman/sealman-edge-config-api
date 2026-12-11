"""Wiring for the extension system: the internal side app and the /extensions
management router.

Business logic lives in `extensions/registry.py`; this module only builds the side
app, mounts the router (with real `db/repos`-backed dependencies, not a module-level
stub), and re-hydrates persisted routes at startup.
"""

import asyncio
import hashlib
import json
import logging
from collections import defaultdict
from typing import DefaultDict, List, Optional, Sequence
from uuid import UUID

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, Request, Response

from auth import validate_jwt
from authorization.abac_permission_check import ABACPermissionCheck
from authorization.grants import grantable_core_permissions
from authorization.permission_types import Extension
from constants import (
    EXTENSIONS_ENABLED,
    EXTENSIONS_FIELD_API_HOST,
    EXTENSIONS_FIELD_API_PORT,
    EXTENSIONS_INTERNAL_API_HOST,
    EXTENSIONS_INTERNAL_API_PORT,
)
from db.repos.extension import ExtensionRepository
from db.repos.role import RoleRepository
from db.repos.user import UserRepository
from db.session import AsyncSessionLocal, get_repository
from exceptions import APIError
from routers.base_api_router import BaseAPIRouter

from periodic_task import create_periodic_task

from . import registry, runtime
from .core_access import mount_core_routes
from .assets import asset_app, cleanup_asset_sessions
from .schemas import (
    DeviceKeyInfo,
    DeviceKeyIssueResponse,
    DeviceKeyRequest,
    ExtensionDetail,
    ExtensionHealthCheckResult,
    GrantableCorePermission,
    ExtensionRegistered,
    ExtensionRegistration,
    ExtensionUiEntry,
    InternalKeyRotateResponse,
)

# Built once at import time: model_json_schema() is a pure function of the model
# definition, not per-request state.
_REGISTRATION_SCHEMA = ExtensionRegistration.model_json_schema()

logger = logging.getLogger("EdgeConfigAPI")

# Separate ASGI apps (not app.mount()) so each can run its own uvicorn.Server on its own
# port/network. The bind address is deployment-configurable; see constants.py and the
# README's "Extension system side apps" section for the network-isolation requirement.
internal_app = FastAPI(
    title="Edge Configuration API — Internal Extension Router",
    description="Service-to-service router for extension microservices, authenticated via X-Internal-Key. Never expose this port publicly.",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@internal_app.get("/", include_in_schema=False)
async def _internal_liveness():
    return {"app": "internal", "status": "ok"}


field_app = FastAPI(
    title="Edge Configuration API — Extension Field Ingress Router",
    description="Device-to-microservice router for extension routes, authenticated via a per-device X-Device-Key. Expose only to the device network path.",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@field_app.get("/", include_in_schema=False)
async def _field_liveness():
    return {"app": "field-ingress", "status": "ok"}


def _build_management_router() -> BaseAPIRouter:
    """Builds the /extensions management router.

    Kept inline here (not under routers/<feature>/router.py) because it's constructed
    together with, and closes over, the two side apps it also mounts/unmounts routes on.
    """
    router = BaseAPIRouter(prefix="/extensions", tags=["Admin – Extensions"])
    register_dep = Depends(ABACPermissionCheck(Extension.REGISTER, device_path=None))
    deregister_dep = Depends(ABACPermissionCheck(Extension.DEREGISTER, device_path=None))
    read_dep = Depends(ABACPermissionCheck(Extension.READ, device_path=None))

    @router.post(
        "",
        summary="Register a new extension",
        description=(
            "Persists an extension's manifest with enabled=false. A freshly-registered "
            "extension is disabled by default; no routes are mounted until it is enabled."
        ),
        response_model=ExtensionRegistered,
        status_code=201,
        dependencies=[register_dep],
    )
    async def register_extension(
        registration: ExtensionRegistration,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> ExtensionRegistered:
        return await registry.register_extension(extension_repo, registration)

    # Registered before "/{name}". A literal "/schema" path segment must be matched
    # before the parameterized route would otherwise capture it as `name="schema"`.
    @router.get(
        "/schema",
        summary="Get the extension registration manifest's JSON Schema",
        description=(
            "Returns ExtensionRegistration.model_json_schema() verbatim, so extension "
            "authors/tooling can validate a manifest before calling POST /extensions. "
            "Stays behind extension.read, same as the other GET routes. It is not a "
            "public document: this API already requires a JWT, and the schema is an "
            "admin artifact, not something anonymous clients need."
        ),
        dependencies=[read_dep],
    )
    async def get_registration_schema() -> dict:
        return _REGISTRATION_SCHEMA

    # Before "/{name}" so the literal segment is not captured as a name.
    @router.get(
        "/core-permissions",
        summary="List the core permissions a manifest may declare",
        description=(
            "The core permissions that `core_permissions` of a manifest may contain in this "
            "installation: the permission catalog, limited by EXTENSIONS_GRANTABLE_PERMISSIONS."
        ),
        response_model=List[GrantableCorePermission],
        dependencies=[read_dep],
    )
    async def list_grantable_core_permissions() -> List[dict]:
        return grantable_core_permissions()

    @router.get(
        "",
        summary="List registered extensions",
        response_model=List[ExtensionDetail],
        dependencies=[read_dep],
    )
    async def list_extensions(
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> List[ExtensionDetail]:
        return await registry.list_extensions(extension_repo)

    # Before "/{name}" so the literal segment is not captured as a name.
    @router.get(
        "/ui",
        summary="UI sections of enabled extensions",
        description=(
            "Open to any authenticated user (no ABAC action). Lists the `ui` section of every "
            "enabled extension; a contribution with `requiredAction` is returned only to users "
            "who hold that action in any team role (scope ignored). Extensions whose UI requires a "
            "bundle action the user lacks are omitted. Cached privately for 60s, varying by Authorization; "
            "honours `If-None-Match`."
        ),
        response_model=List[ExtensionUiEntry],
    )
    async def list_extension_uis(
        request: Request,
        auth_context: dict = Depends(validate_jwt),
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
        user_repo: UserRepository = Depends(get_repository(UserRepository)),
    ) -> Response:
        user_id = auth_context.get("oid") or auth_context.get("sub")
        user_data = await user_repo.get_teams_with_roles_and_scopes(user_id)
        entries = await registry.list_extension_uis(extension_repo, user_data)
        body = json.dumps(
            [e.model_dump(mode="json", by_alias=True, exclude_none=True) for e in entries],
            separators=(",", ":"),
        )
        etag = f'"{hashlib.sha256(body.encode()).hexdigest()}"'
        # Vary keeps a private browser cache entry from answering a different account.
        headers = {"Cache-Control": "private, max-age=60", "ETag": etag, "Vary": "Authorization"}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(content=body, media_type="application/json", headers=headers)

    @router.get(
        "/{name}",
        summary="Get one registered extension",
        response_model=ExtensionDetail,
        dependencies=[read_dep],
    )
    async def get_extension(
        name: str,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> ExtensionDetail:
        return await registry.get_extension(extension_repo, name)

    @router.put(
        "/{name}",
        summary="Replace an extension's manifest",
        description=(
            "Replaces the entire manifest in one database transaction; never changes "
            "`enabled`. If the extension is currently enabled, its routes are rebuilt and "
            "swapped in after that commit; if they cannot be built, the extension is disabled. "
            "Refuses (409) to drop an action still "
        ),
        response_model=ExtensionDetail,
        dependencies=[register_dep],
    )
    async def replace_extension(
        name: str,
        registration: ExtensionRegistration,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> ExtensionDetail:
        async with _extension_locks[name]:
            detail = await registry.replace_extension(extension_repo, name, registration)
            if not detail.enabled:
                return detail
            # New route ids only exist after the commit, so this build cannot precede it.
            try:
                built = await _build_persisted_routes(extension_repo, name)
            except Exception as exc:
                logger.exception(f"Replaced extension '{name}' could not be mounted; disabling it")
                runtime.publish_routes(_public_app, internal_app, field_app, name, None)
                await registry.disable_extension(extension_repo, name)
                raise APIError(f"Extension '{name}' was saved but could not be mounted and was disabled: {exc}", 500)
            runtime.publish_routes(_public_app, internal_app, field_app, name, built)
            return detail

    @router.delete(
        "/{name}",
        summary="Deregister an extension",
        description=(
            "Strips this extension's actions from every role that holds them, deletes the "
            "extension and leftover Action rows in one transaction, then unmounts live routes."
        ),
        status_code=204,
        dependencies=[deregister_dep],
    )
    async def delete_extension(
        name: str,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
        role_repo: RoleRepository = Depends(get_repository(RoleRepository)),
    ) -> None:
        async with _extension_locks[name]:
            await registry.deregister_extension(extension_repo, role_repo, name)
            runtime.publish_routes(_public_app, internal_app, field_app, name, None)

    @router.post(
        "/{name}/enable",
        summary="Enable an extension",
        description=(
            "Re-fetches every body_ref schema (the retry for unreachable_ref), then "
            "mounts every persisted route onto the correct app by visibility. Disable "
            "and enable again to retry a failed upstream OpenAPI fetch without a restart."
        ),
        response_model=ExtensionDetail,
        dependencies=[register_dep],
    )
    async def enable_extension(
        name: str,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> ExtensionDetail:
        async with _extension_locks[name]:
            # Refetch before mount so a previously unreachable body_ref can flip to
            # upstream_declared without a process restart. See registry.refresh_extension_ref_schemas.
            await registry.refresh_extension_ref_schemas(extension_repo, name)
            try:
                built = await _build_persisted_routes(extension_repo, name)
            except Exception as exc:
                logger.exception(f"Extension '{name}' could not be mounted; it stays disabled")
                raise APIError(f"Extension '{name}' could not be mounted: {exc}", 500)
            detail = await registry.enable_extension(extension_repo, name)
            runtime.publish_routes(_public_app, internal_app, field_app, name, built)
            return detail

    @router.post(
        "/{name}/disable",
        summary="Disable an extension",
        description="Unmounts every live route for this extension. RBAC grants and issued keys are untouched.",
        response_model=ExtensionDetail,
        dependencies=[deregister_dep],
    )
    async def disable_extension(
        name: str,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> ExtensionDetail:
        async with _extension_locks[name]:
            detail = await registry.disable_extension(extension_repo, name)
            runtime.publish_routes(_public_app, internal_app, field_app, name, None)
            return detail

    @router.post(
        "/{name}/health-check",
        summary="Check an extension's upstream health now",
        description=(
            "Runs a fresh health check of every one of this extension's upstreams and "
            "persists the result. A plain GET never triggers a check on its own, it "
            "only ever returns whatever was last persisted here. Gated by extension.read, "
            "not extension.register: this refreshes a status the settings page shows, "
            "it does not change the manifest."
        ),
        response_model=ExtensionHealthCheckResult,
        dependencies=[read_dep],
    )
    async def check_extension_health(
        name: str,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> ExtensionHealthCheckResult:
        return await registry.check_extension_health(extension_repo, name)

    @router.post(
        "/{name}/internal-key/rotate",
        summary="Rotate an extension's internal key",
        description=(
            "Issues a fresh X-Internal-Key and invalidates the previous one immediately. "
            "The raw key is only ever returned here. Never re-readable via GET."
        ),
        response_model=InternalKeyRotateResponse,
        dependencies=[register_dep],
    )
    async def rotate_internal_key(
        name: str,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> InternalKeyRotateResponse:
        raw_key = await registry.rotate_internal_key(extension_repo, name)
        return InternalKeyRotateResponse(internal_key=raw_key)

    @router.post(
        "/{name}/device-keys",
        summary="Issue a device key",
        description=(
            "Issues (or replaces) the X-Device-Key one device uses for this extension's "
            "`device` routes. Replacement atomically revokes the previous record and preserves "
            "its metadata in history. The device must exist. The raw key is only ever returned here."
        ),
        response_model=DeviceKeyIssueResponse,
        status_code=201,
        dependencies=[register_dep],
    )
    async def issue_device_key(
        name: str,
        payload: DeviceKeyRequest,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> DeviceKeyIssueResponse:
        issued = await registry.issue_device_key(
            extension_repo, name, payload.device_id, payload.module_id, payload.label, payload.description,
        )
        return DeviceKeyIssueResponse(**issued)

    @router.get(
        "/{name}/device-keys",
        summary="List active and revoked device keys (metadata only)",
        response_model=List[DeviceKeyInfo],
        dependencies=[read_dep],
    )
    async def list_device_keys(
        name: str,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> List[DeviceKeyInfo]:
        if not await extension_repo.extension_exists(name):
            raise APIError(f"Extension '{name}' not found", 404)
        return await extension_repo.list_device_keys(name)

    @router.delete(
        "/{name}/device-keys/{device_id}",
        summary="Revoke the active key for a device",
        status_code=204,
        dependencies=[register_dep],
    )
    async def revoke_device_key(
        name: str,
        device_id: str,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> None:
        if not await extension_repo.revoke_device_key(name, device_id):
            raise APIError(f"No device key for '{device_id}' on extension '{name}'", 404)

    @router.delete(
        "/{name}/device-keys/by-id/{key_id}",
        summary="Revoke a device key by its record ID",
        status_code=204,
        dependencies=[register_dep],
    )
    async def revoke_device_key_by_id(
        name: str,
        key_id: UUID,
        extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    ) -> None:
        if not await extension_repo.revoke_device_key_by_id(name, key_id):
            raise APIError(f"No active device key '{key_id}' on extension '{name}'", 404)

    return router


_public_app: Optional[FastAPI] = None

# Serializes lifecycle changes per extension; one process only (see README).
_extension_locks: DefaultDict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


async def _build_persisted_routes(extension_repo: ExtensionRepository, name: str) -> runtime.BuiltRoutes:
    upstreams = await extension_repo.list_upstreams(name)
    routes = await extension_repo.list_routes(name)
    return runtime.build_routes(_public_app, internal_app, field_app, name, upstreams, routes)


def setup_extensions(app: FastAPI, core_routers: Sequence[APIRouter]) -> None:
    """Mounts the static /extensions management API and the authenticated /ext-ui asset
    application onto the public app, and the core routers onto the internal app, where
    extensions call them with their internal key."""
    global _public_app
    _public_app = app
    app.include_router(_build_management_router())
    mount_core_routes(internal_app, core_routers)
    app.mount("/ext-ui", asset_app, name="ext-ui")


async def hydrate_all_routes() -> None:
    """Re-mounts persisted, enabled extension routes at startup, on both apps. Also
    re-fetches every `body_ref` route's upstream OpenAPI schema first (see
    registry.refresh_ref_schemas), so a route that was `unreachable_ref` when the
    process last started flips to `upstream_declared` (or vice versa) without a manual
    PUT, purely by restarting. Failures are logged; they never abort API startup."""
    if _public_app is None:
        return
    async with AsyncSessionLocal() as session:
        extension_repo = get_repository(ExtensionRepository)(session)
        try:
            await registry.refresh_ref_schemas(extension_repo)
        except Exception:
            logger.exception("Startup refresh of extension body schemas failed; mounting stored schemas")
            await session.rollback()
        try:
            await runtime.load_all_routes(_public_app, internal_app, field_app, extension_repo)
        except Exception:
            logger.exception("Could not load extension routes; the API starts without them")


def start_asset_session_cleanup() -> List[asyncio.Task]:
    if not EXTENSIONS_ENABLED:
        return []
    return [
        asyncio.create_task(
            create_periodic_task(func=cleanup_asset_sessions, interval=15 * 60, initial_delay=60)
        )
    ]


def start_side_apps() -> List[asyncio.Task]:
    """Starts the internal and field-ingress side apps as tasks on the caller's running event loop."""
    if not EXTENSIONS_ENABLED:
        return []

    tasks = []
    for side_app, host, port, label in (
        (internal_app, EXTENSIONS_INTERNAL_API_HOST, EXTENSIONS_INTERNAL_API_PORT, "internal"),
        (field_app, EXTENSIONS_FIELD_API_HOST, EXTENSIONS_FIELD_API_PORT, "field ingress"),
    ):
        server = uvicorn.Server(uvicorn.Config(side_app, host=host, port=port, log_level="info"))
        server.install_signal_handlers = lambda: None  # the public app's uvicorn already owns this
        logger.info(f"Starting extension side app: {label} on {host}:{port}")
        tasks.append(asyncio.create_task(_serve_side_app(server, label, host, port)))
    return tasks


async def _serve_side_app(server: uvicorn.Server, label: str, host: str, port: int) -> None:
    try:
        await server.serve()
    except SystemExit:
        # uvicorn calls sys.exit() when startup fails, e.g. the port is already bound.
        logger.error(
            f"Extension {label} app could not start on {host}:{port} "
            f"(port in use by another worker or a stale process?). "
            f"Its extension routes are unavailable in this process; the public API keeps running."
        )
