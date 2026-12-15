"""Lets extensions call core routes on the internal app with their `X-Internal-Key`.

The core routers are mounted there under `CORE_PREFIX`, and the app's `validate_jwt` is
replaced by a key check that returns an `ExtensionCaller`. The usual permission checks
then run with the permissions the extension's manifest declares (`core_permissions`),
see `authorization/grants.py`. A route without a permission check is never mounted.
"""

from typing import Iterator, Optional, Sequence

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.dependencies.models import Dependant
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from auth import ensure_user_exists, get_user_with_provisioning, require_admin, validate_jwt
from authorization.abac_permission_check import (
    ABACAnyPermissionCheck,
    ABACDeviceCreateCheck,
    ABACDeviceListFilter,
    ABACPermissionCheck,
)
from authorization.grants import ExtensionCaller, extension_caller_context, grantable_core_permission_names
from db.repos.extension import ExtensionRepository
from db.session import get_repository
from exceptions import APIError
from helper import AuditTrail

from .security import hash_key

# Core routes live under this prefix on the internal app. Core has root-level routes such
# as `/{device}/metadata` that would otherwise hide the extensions' own `internal` routes.
CORE_PREFIX = "/core"

_PERMISSION_CHECKS = (ABACPermissionCheck, ABACDeviceCreateCheck, ABACAnyPermissionCheck, ABACDeviceListFilter)
# These work on a user row, which an extension does not have.
_USER_ONLY_DEPENDENCIES = (ensure_user_exists, require_admin, get_user_with_provisioning)


async def extension_caller(
    request: Request,
    x_internal_key: Optional[str] = Header(None, alias="X-Internal-Key"),
    extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
) -> ExtensionCaller:
    """Stands in for `validate_jwt` on the internal app: the caller is the enabled
    extension that owns the presented key."""
    access = f"internal {request.method} {request.url.path}"
    if not x_internal_key:
        await AuditTrail.log("unknown", f"{access} rejected: missing X-Internal-Key")
        raise HTTPException(status_code=401, detail="Missing X-Internal-Key")
    row = await extension_repo.find_enabled_extension_by_key_hash(hash_key(x_internal_key))
    if row is None:
        await AuditTrail.log("unknown", f"{access} rejected: invalid X-Internal-Key")
        raise HTTPException(status_code=401, detail="Invalid X-Internal-Key")
    await AuditTrail.log(f"extension:{row['name']}", access)
    # The setting is the limit at each call too: a permission that the operator no longer
    # permits stops at the next start of the API, without a new manifest.
    grantable = grantable_core_permission_names()
    return extension_caller_context(row["name"], [p for p in row["core_permissions"] if p in grantable])


def _dependency_calls(dependant: Dependant) -> Iterator[object]:
    yield dependant.call
    for sub_dependant in dependant.dependencies:
        yield from _dependency_calls(sub_dependant)


def is_extension_callable(route: APIRoute) -> bool:
    """True when the route has a permission check and needs no user row."""
    calls = list(_dependency_calls(route.dependant))
    if any(call in _USER_ONLY_DEPENDENCIES for call in calls):
        return False
    return any(isinstance(call, _PERMISSION_CHECKS) for call in calls)


async def _handle_api_error(_: Request, ex: APIError) -> JSONResponse:
    """Core routes and permission checks raise `APIError`; answer it as the public app does."""
    return JSONResponse(status_code=ex.status_code, content={"message": ex.message})


def mount_core_routes(internal_app: FastAPI, routers: Sequence[APIRouter]) -> None:
    """Mounts the callable routes of `routers` on the internal app, in the given order.

    Takes the router objects, not the public app's routes: the public app adds its
    user-provisioning dependency to every route it includes.
    """
    internal_app.dependency_overrides[validate_jwt] = extension_caller
    internal_app.add_exception_handler(APIError, _handle_api_error)
    for router in routers:
        callable_routes = APIRouter()
        callable_routes.routes = [
            route for route in router.routes if isinstance(route, APIRoute) and is_extension_callable(route)
        ]
        internal_app.include_router(callable_routes, prefix=CORE_PREFIX)
