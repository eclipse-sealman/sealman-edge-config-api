import asyncio
import logging
from typing import Set
from fastapi import FastAPI, Request, HTTPException, Security
from fastapi.openapi.docs import (
    get_swagger_ui_html,
    get_swagger_ui_oauth2_redirect_html,
)
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from auth import validate_jwt, ensure_user_exists, SWAGGER_CLIENT_ID, refresh_jwks_cache, fetch_oidc_issuer
from contextlib import asynccontextmanager
from constants import (
    DEVICE_CACHE_INTERVAL,
    DEVICE_CONFIG_RECONCILE_INTERVAL,
    DEVICE_DISCOVERY_INTERVAL,
    IOT_HUB_NAME,
    CORS_ALLOWED_ORIGINS,
    VERSION,
    ROOT_PATH,
    ALLOW_STARTUP_WITHOUT_OIDC,
    BOOTSTRAP_ENABLED,
    ENABLE_DOCS,
    EXTENSIONS_ENABLED,
)

from db.repos.device import DeviceRepository
from exceptions import APIError
from db.session import AsyncSessionLocal, get_repository
from db.migration import run_migrations
from extensions import hydrate_all_routes, setup_extensions, start_asset_session_cleanup, start_side_apps
from periodic_task import create_periodic_task
from routers.devices.device_discovery import run_device_discovery
from routers.devices.routes.get_devices import populate_cache_from_iot_hub_query
from routers.smart_ems.device_config.task_processor import process_pending_config_applies
from routers.smart_ems.password_renewal_task_processor import (
    process_password_renewal_tasks,
)
from smart_ems import init_smart_ems
from bootstrap import bootstrap_sems
from bootstrap.template_defaults import seed_sems_connection_defaults
from authorization.sync_permissions import sync_permissions_to_db
from helper import AuditTrail

from routers.cmd_proxy.router import cmd_proxy
from routers.general.router import general
from routers.module_config.router import module_config
from routers.module_config.templates_router import module_config_template_groups, module_config_templates, module_config_devices
from routers.smart_ems.router import smart_ems
from routers.password.router import password, is_password_path, prevent_password_caching
from routers.network_discovery.router import network_discovery
from routers.auth.router import auth
from routers.lines.router import lines
from routers.platform_configuration.router import platform_config
from routers.branding.router import branding
from routers.branding.public import public_app
from routers.compose_deployments.router import compose_deployment, active_deployment
from routers.devices.router import devices
from routers.endpoint.router import endpoints
from routers.service.router import services
from routers.field_files.router import field_files
from routers.device_type.router import device_types
from routers.deployment_management.router import deployment_management
from routers.deployment_management.dispatcher import process_deployment_dispatch_jobs
from routers.ui_metrics.router import ui_metrics

# logger config
logger = logging.getLogger("EdgeConfigAPI")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    log_handler = logging.StreamHandler()
    log_formatter = logging.Formatter(fmt="%(levelname)s:     %(asctime)s >> %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    log_handler.setFormatter(log_formatter)
    logger.addHandler(log_handler)

logger.info(f"Edge-Config-API ({VERSION})")
background_tasks: Set[asyncio.Task] = set()


async def populate_cache_from_iot_hub_query_wrapper():
    async with AsyncSessionLocal() as session:
        repo_factory = get_repository(DeviceRepository)
        repo = repo_factory(session)
        await populate_cache_from_iot_hub_query(repo)


def _register_extensions_router(target_app: FastAPI) -> None:
    if not EXTENSIONS_ENABLED:
        logger.info("Extensions disabled by EXTENSIONS_ENABLED=false")
        return
    setup_extensions(target_app, CORE_ROUTERS)


async def _start_extensions() -> list[asyncio.Task]:
    if not EXTENSIONS_ENABLED:
        return []
    await hydrate_all_routes()
    return start_side_apps() + start_asset_session_cleanup()


@asynccontextmanager
async def lifespan(_: FastAPI):
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, run_migrations)

    await sync_permissions_to_db()
    await seed_sems_connection_defaults()

    jwks_refresh_task = None

    try:
        await fetch_oidc_issuer()
        jwks_refresh_task = asyncio.create_task(refresh_jwks_cache())
    except Exception as ex:
        if not ALLOW_STARTUP_WITHOUT_OIDC:
            raise

        logger.warning(
            "OIDC discovery unavailable during startup. "
            "Continuing because ALLOW_STARTUP_WITHOUT_OIDC=true. "
            f"Authentication-protected requests may fail until the provider is reachable: {ex}"
        )

    if BOOTSTRAP_ENABLED:
        await bootstrap_sems()

    sems_token_refresh = asyncio.create_task(init_smart_ems())

    background_tasks.add(
        asyncio.create_task(
            create_periodic_task(
                func=populate_cache_from_iot_hub_query_wrapper,
                interval=DEVICE_CACHE_INTERVAL,
            )
        )
    )

    background_tasks.add(
        asyncio.create_task(
            create_periodic_task(
                func=process_password_renewal_tasks,
                interval=(30 * 60),  # every 30 minutes,
                initial_delay=60,  # initial delay of 1 minute
            )
        )
    )

    background_tasks.add(
        asyncio.create_task(
            create_periodic_task(
                func=process_deployment_dispatch_jobs,
                interval=1,
                initial_delay=5,
            )
        )
    )

    background_tasks.add(
        asyncio.create_task(
            create_periodic_task(
                 func=process_pending_config_applies,
                interval=DEVICE_CONFIG_RECONCILE_INTERVAL,
                initial_delay=90,
            )
        )
    )

    background_tasks.add(
        asyncio.create_task(
            create_periodic_task(
                func=run_device_discovery,
                interval=DEVICE_DISCOVERY_INTERVAL,
                initial_delay=60,  # the first scan waits for the SEMS login; before the login a scan is skipped
            )
        )
    )

    background_tasks.update(await _start_extensions())

    yield

    if jwks_refresh_task is not None:
        jwks_refresh_task.cancel()
    sems_token_refresh.cancel()

    for task in background_tasks:
        task.cancel()

    if background_tasks:
        await asyncio.gather(*background_tasks, return_exceptions=True)


# init api -> run in terminal: 'uvicorn main:app'
app = FastAPI(
    title="Edge Configuration API",
    description=f"API for configuring Edge Device Modules on IoTHub ({IOT_HUB_NAME}).",
    version=VERSION,
    root_path=ROOT_PATH,
    lifespan=lifespan,
    dependencies=[Security(ensure_user_exists)],  # Every request: validate token + auto-provision user
    docs_url=None,
    redoc_url=None,
    openapi_url="/openapi.json",
    swagger_ui_oauth2_redirect_url="/docs/oauth2-redirect",
    swagger_ui_init_oauth={
        "usePkceWithAuthorizationCodeGrant": True,
        "clientId": SWAGGER_CLIENT_ID,
    },
)

allowed_origins = []
if CORS_ALLOWED_ORIGINS is not None:
    allowed_origins.extend(CORS_ALLOWED_ORIGINS.split(","))

# add cors middleware to api
app.add_middleware(
    CORSMiddleware,  # type: ignore[arg-type]
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


# add http middleware to log the called route path to audit-trail
@app.middleware("http")
async def add_path_to_audit_trail_log(request: Request, call_next):
    query_params = ""
    if len(request.query_params) != 0:
        query_params = f"?{request.query_params}"
    await AuditTrail.log_route(f"{request.method} {request.url.path}{query_params}")
    response = await call_next(request)
    if is_password_path(request.url.path):
        prevent_password_caching(response)
    if request.scope["path"].startswith("/ext-ui") and "cache-control" not in response.headers:
        # Paths the mounted asset app never matches (e.g. control characters) are answered by this app.
        response.headers["Cache-Control"] = "no-store"
    return response


# mount statics
app.mount("/static", StaticFiles(directory="static"), name="static")
# Unauthenticated endpoints (no global auth dependency), e.g. GET /public/branding
app.mount("/public", public_app, name="public")

# The core routers, in matching order. The public app serves them all; the extension system also
# mounts them on the internal app (see extensions/core_access.py), so a router is added here only.
CORE_ROUTERS = (
    auth,
    general,
    compose_deployment,
    endpoints,
    services,
    field_files,
    device_types,
    deployment_management,
    active_deployment,
    module_config,
    module_config_template_groups,
    module_config_templates,
    module_config_devices,
    smart_ems,
    password,
    cmd_proxy,
    network_discovery,
    lines,
    platform_config,
    branding,
    devices,
    ui_metrics,
)

for core_router in CORE_ROUTERS:
    app.include_router(core_router)

_register_extensions_router(app)


# Register docs routes as plain Starlette routes so they bypass the global JWT dependency
async def _swagger_ui(_: Request):
    root = ROOT_PATH or ""
    return get_swagger_ui_html(
        openapi_url=f"{root}/openapi.json",
        title="",
        oauth2_redirect_url=f"{root}/docs/oauth2-redirect",
        swagger_favicon_url="/static/api-logo.png",
        init_oauth=app.swagger_ui_init_oauth,
        swagger_ui_parameters=app.swagger_ui_parameters,
    )


async def _swagger_redirect(_: Request):
    return get_swagger_ui_oauth2_redirect_html()


if ENABLE_DOCS:
    app.add_route("/docs", _swagger_ui, include_in_schema=False)
    app.add_route("/docs/oauth2-redirect", _swagger_redirect, include_in_schema=False)


# exception handlers
@app.exception_handler(APIError)
async def handle_api_error(request: Request, ex: APIError):
    logger.error(f"APIError: [{ex}]")
    return JSONResponse(
        status_code=ex.status_code,
        content={"message": str(ex) if is_password_path(request.url.path) else f"{ex.message}"},
    )


@app.exception_handler(HTTPException)
async def handle_http_exception(_: Request, ex: HTTPException):
    logger.error(f"HTTPException: [{ex}]")
    return JSONResponse(status_code=ex.status_code, content={"message": f"{ex.detail}"})


@app.exception_handler(RequestValidationError)
async def handle_fast_api_req_validation_error(_: Request, ex: RequestValidationError):
    logger.error(f"RequestValidationError: [{ex}]")
    errors = [
        {
            "location": ".".join(str(part) for part in error["loc"] if part != "body"),
            "message": error["msg"],
        }
        for error in ex.errors()
    ]
    return JSONResponse(status_code=400, content={"message": "Request validation failed", "errors": errors})


@app.exception_handler(Exception)
async def handle(request: Request, ex):
    if is_password_path(request.url.path):
        logger.error("Unhandled password operation failure (%s)", type(ex).__name__)
        response = JSONResponse(
            status_code=500,
            content={"message": "Password operation failed; check server diagnostics."},
        )
        prevent_password_caching(response)
        return response
    logger.error(f"Unhandled exception: [{ex}]")
    return JSONResponse(status_code=500, content={"message": str(ex)})


# startup with uvicorn if the script executed correctly
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="localhost", port=int(5000))
