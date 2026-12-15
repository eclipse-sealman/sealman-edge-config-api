"""Authenticated delivery of extension UI bundles under the app's own origin.

A dedicated ASGI app, mounted at `/ext-ui`, with its own explicit authentication: the
main app's global bearer dependency does not apply to mounted apps, and it must not be
weakened for them.

- `POST /ext-ui/_session`: bearer JWT + allowed browser Origin -> asset session cookie.
- `DELETE /ext-ui/_session`: current cookie + allowed browser Origin -> revoke and expire.
- `GET|HEAD /ext-ui/<name>/<path>`: cookie -> permission check -> private upstream.

The cookie carries only an opaque secret. Its hash keys a PostgreSQL row; authorization is
recomputed from current user, role, extension and UI state on every request.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

import auth
import constants
from db.repos.extension import ExtensionRepository
from db.repos.extension_asset_session import ExtensionAssetSessionRepository
from db.repos.user import UserRepository
from db.session import AsyncSessionLocal, get_repository
from exceptions import APIError

from . import registry
from .security import generate_key, hash_key
from .upstreams import http as http_upstream

logger = logging.getLogger("EdgeConfigAPI")

COOKIE_NAME = "sealman_ext_assets"
# Not a `__Host-` cookie: that prefix demands Path=/, and this cookie must stay scoped to /ext-ui/.
COOKIE_PATH = "/ext-ui/"
_NO_STORE = "no-store"
_FORBIDDEN_QUERY_PARAMS = frozenset(
    {"access_token", "token", "id_token", "authorization", "auth", "key", "url", "upstream", "upstream_url", "target"}
)
_MAX_ASSET_PATH_LENGTH = 1024
# Sec-Fetch-Site values accepted on asset reads: the app's own origin, or a direct navigation.
_ASSET_FETCH_SITES = frozenset({"same-origin", "none"})
# Encoded forms of the separators/escapes a server or intermediary could normalize
# differently from us. Never decoded; the request is refused instead.
_AMBIGUOUS_ENCODINGS = ("%2f", "%5c", "%2e", "%25", "%00", "%3b")


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse({"message": message}, status_code=status_code, headers={"Cache-Control": _NO_STORE})


class _NoStoreMiddleware:
    """Pure ASGI (not BaseHTTPMiddleware) so streamed bodies and disconnects stay untouched."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_no_store(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() not in (b"cache-control", b"expires", b"pragma")]
                headers.append((b"cache-control", _NO_STORE.encode()))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_no_store)


asset_app = FastAPI(
    title="Edge Configuration API — Extension Assets",
    description="Authenticated delivery of extension UI bundles. Mounted at /ext-ui.",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
asset_app.add_middleware(_NoStoreMiddleware)


@asset_app.exception_handler(APIError)
async def _handle_api_error(_: Request, ex: APIError):
    logger.error(f"Extension asset APIError: [{ex}]")
    return _error(ex.status_code, str(ex.message["message"]))


@asset_app.exception_handler(StarletteHTTPException)
async def _handle_http_exception(_: Request, ex: StarletteHTTPException):
    logger.error(f"Extension asset HTTPException: [{ex}]")
    return _error(ex.status_code, f"{ex.detail}")


@asset_app.exception_handler(RequestValidationError)
async def _handle_validation_error(_: Request, ex: RequestValidationError):
    logger.error(f"Extension asset RequestValidationError: [{ex}]")
    return _error(400, "Request validation failed")


@asset_app.exception_handler(SQLAlchemyError)
async def _handle_database_error(_: Request, ex: SQLAlchemyError):
    logger.error(f"Extension asset database failure ({type(ex).__name__})")
    return _error(503, "Service temporarily unavailable")


@asset_app.exception_handler(Exception)
async def _handle_unexpected(_: Request, ex: Exception):
    logger.error(f"Extension asset unhandled exception ({type(ex).__name__})")
    return _error(500, "Internal server error")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _allowed_origins() -> List[str]:
    return [o.strip().rstrip("/").lower() for o in (constants.CORS_ALLOWED_ORIGINS or "").split(",") if o.strip()]


async def require_app_origin(request: Request) -> None:
    """CSRF guard for the cookie-bearing session endpoints. The Origin must be one of the
    configured frontend origins; Host/X-Forwarded-Host are never used to decide. Fetch
    Metadata, when sent, must say same-origin (defense in depth only)."""
    origin = request.headers.get("origin")
    if not origin or origin.strip().rstrip("/").lower() not in _allowed_origins():
        raise APIError("Origin not allowed", 403)
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site != "same-origin":
        raise APIError("Cross-site request not allowed", 403)


def _set_cookie(response: Response, secret: str, expires_at: datetime, now: datetime) -> None:
    response.set_cookie(
        COOKIE_NAME,
        secret,
        max_age=max(int((expires_at - now).total_seconds()), 0),
        expires=expires_at,
        path=COOKIE_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )


def _expire_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH, secure=True, httponly=True, samesite="lax")


def _session_expiry(auth_context: dict, now: datetime) -> datetime:
    """Ten minutes by default, never beyond the JWT that established or renewed the session."""
    expires_at = now + timedelta(seconds=constants.EXTENSIONS_ASSET_SESSION_TTL_SECONDS)
    token_exp = auth_context.get("exp")
    if isinstance(token_exp, (int, float)):
        expires_at = min(expires_at, datetime.fromtimestamp(token_exp, tz=timezone.utc))
    return expires_at


async def _current_issuer() -> str:
    if auth.OIDC_ISSUER is None:
        try:
            await auth.ensure_oidc_initialized()
        except Exception:
            raise APIError("Authentication provider unavailable", 503)
    return auth.OIDC_ISSUER


@asset_app.post("/_session", dependencies=[Depends(require_app_origin)])
async def establish_session(
    request: Request,
    response: Response,
    auth_context: dict = Depends(auth.ensure_user_exists),
    session_repo: ExtensionAssetSessionRepository = Depends(get_repository(ExtensionAssetSessionRepository)),
) -> Dict[str, Any]:
    """Creates or renews the caller's asset session. The secret is delivered only in
    Set-Cookie; the body carries metadata. A cookie that belongs to a different identity
    is revoked, never inherited."""
    user_id = auth_context.get("oid") or auth_context.get("sub")
    issuer = auth_context.get("iss")
    if not issuer:
        raise APIError("token is missing issuer", 401)
    now = _now()
    expires_at = _session_expiry(auth_context, now)

    presented = request.cookies.get(COOKIE_NAME)
    secret: Optional[str] = None
    if presented:
        existing = await session_repo.get_active(hash_key(presented), now)
        if existing and existing["user_id"] == user_id and existing["issuer"] == issuer:
            if await session_repo.extend(existing["id"], user_id, issuer, now, expires_at):
                secret = presented
        elif existing:
            await session_repo.revoke(hash_key(presented), now)
    if secret is None:
        secret = generate_key()
        await session_repo.create(hash_key(secret), user_id, issuer, expires_at)

    _set_cookie(response, secret, expires_at, now)
    return {
        "user_id": user_id,
        "issuer": issuer,
        "expires_at": expires_at.isoformat(),
        "server_time": now.isoformat(),
    }


@asset_app.delete("/_session", status_code=204, dependencies=[Depends(require_app_origin)])
async def revoke_session(
    request: Request,
    session_repo: ExtensionAssetSessionRepository = Depends(get_repository(ExtensionAssetSessionRepository)),
) -> Response:
    presented = request.cookies.get(COOKIE_NAME)
    if presented:
        await session_repo.revoke(hash_key(presented), _now())
    response = Response(status_code=204)
    _expire_cookie(response)
    return response


def _validated_asset_segments(request: Request, asset_path: str) -> List[str]:
    """Rejects, rather than normalizes, any path that two parsers could read differently."""
    raw = (request.scope.get("raw_path") or b"").decode("latin-1").lower()
    if "\\" in asset_path or any(token in raw for token in _AMBIGUOUS_ENCODINGS):
        raise APIError("Invalid asset path", 400)
    if not asset_path or len(asset_path) > _MAX_ASSET_PATH_LENGTH:
        raise APIError("Invalid asset path", 400)
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch == ";" for ch in asset_path):
        raise APIError("Invalid asset path", 400)
    segments = asset_path.split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        raise APIError("Invalid asset path", 400)
    return segments


def _forwarded_query(request: Request) -> List[Tuple[str, str]]:
    items = request.query_params.multi_items()
    if any(name.lower() in _FORBIDDEN_QUERY_PARAMS for name, _ in items):
        raise APIError("Query parameter not allowed", 400)
    return items


@asset_app.api_route("/{name}/{asset_path:path}", methods=["GET", "HEAD"])
async def serve_asset(
    name: str,
    asset_path: str,
    request: Request,
    session_repo: ExtensionAssetSessionRepository = Depends(get_repository(ExtensionAssetSessionRepository)),
    extension_repo: ExtensionRepository = Depends(get_repository(ExtensionRepository)),
    user_repo: UserRepository = Depends(get_repository(UserRepository)),
) -> Response:
    presented = request.cookies.get(COOKIE_NAME)
    # A browser sends Fetch Metadata on every request; the app only ever loads its own origin. This keeps a
    # same-site page (e.g. a sibling subdomain) from loading the bundle with the user's cookie. Clients that
    # send no Fetch Metadata are unaffected.
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site not in _ASSET_FETCH_SITES:
        raise APIError("Cross-site request not allowed", 403)
    if not presented:
        raise APIError("Asset session required", 401)
    session = await session_repo.get_active(hash_key(presented), _now())
    if session is None or session["issuer"] != await _current_issuer():
        raise APIError("Asset session expired or invalid", 401)

    segments = _validated_asset_segments(request, asset_path)
    query = _forwarded_query(request)

    upstream = await registry.get_ui_asset_target(extension_repo, name)
    if upstream is not None and upstream.get("required_action"):
        user_data = await user_repo.get_teams_with_roles_and_scopes(session["user_id"])
        if not registry.user_may_download_bundle(upstream["required_action"], user_data):
            upstream = None
    # One answer for "does not exist" and "not permitted": the status must not reveal gated extensions.
    if upstream is None:
        raise APIError("Extension UI not found", 404)

    # The upstream is reached only after every database read; the connection must not
    # stay pinned for the duration of a long streamed response.
    await extension_repo.release_connection()
    url = (
        upstream["base_url"].rstrip("/")
        + f"{registry.UI_ASSET_PREFIX}{quote(name, safe='')}/"
        + "/".join(quote(segment, safe="") for segment in segments)
    )
    return await http_upstream.stream_asset(request, url, query)


async def cleanup_asset_sessions() -> None:
    """Periodic housekeeping only; expiry and revocation are enforced on every read."""
    async with AsyncSessionLocal() as session:
        repo = get_repository(ExtensionAssetSessionRepository)(session)
        removed = await repo.delete_stale(_now())
        if removed:
            logger.info(f"Removed {removed} stale extension asset sessions")
