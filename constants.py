import os
from dotenv import load_dotenv
import base64

load_dotenv()

# AAD login URL
AZURE_AD_INSTANCE = "https://login.microsoftonline.com/"

# Max NAT Rules in SEMS Device Templates
MAX_NAT_ROUTES = 3

# Key for saving device secret information in SEMS
DEVICE_AUTHENTICATION_SECRET_KEY = "admin"

DEFAULT_SEMS_TEMPLATE_BLOB_CONTAINER_NAME = "sems-device-template"
DEFAULT_SEMS_TEMPLATE_BLOB_FILE_NAME = "default-template.json"

# load environment
ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
ROOT_PATH = os.getenv("ROOT_PATH", "")
ENABLE_DOCS = os.getenv("ENABLE_DOCS", "false").lower() == "true"
IOT_HUB_NAME = os.getenv("IOT_HUB_NAME")
SAS_TOKEN = os.getenv("SAS_TOKEN")
CORS_ALLOWED_ORIGINS = os.getenv("CORS_ALLOWED_ORIGINS")
VERSION = os.getenv("VERSION", "local-dev")
ALLOW_INSECURE_HTTPS = os.getenv("ALLOW_INSECURE_HTTPS", "false").lower() == "true"
ALLOW_STARTUP_WITHOUT_OIDC = (
    os.getenv("ALLOW_STARTUP_WITHOUT_OIDC", "false").lower() == "true"
)
# use protocol http or https if provided, else use https
SEMS_URL = os.getenv("SEMS_URL")
if SEMS_URL:
    SEMS_URL = (
        SEMS_URL
        if SEMS_URL.startswith(("http://", "https://"))
        else f"https://{SEMS_URL}"
    )
SEMS_USER = os.getenv("SEMS_USER")
SEMS_PW = os.getenv("SEMS_PW")
SEMS_LOOKUP_INTERVAL = os.getenv("SEMS_LOOKUP_INTERVAL")
DEVICE_CACHE_INTERVAL = int(
    os.getenv("DEVICE_CACHE_INTERVAL", "60")
)  # in seconds, default 1 minute
# how often the background job checks if devices have applied their activated configuration
DEVICE_CONFIG_RECONCILE_INTERVAL = int(os.getenv("DEVICE_CONFIG_RECONCILE_INTERVAL", "60"))  # in seconds

# Authentication Provider Configuration
_auth_provider = os.getenv("AUTHENTICATION_PROVIDER", "keycloak").lower()
if _auth_provider not in ["entra", "keycloak"]:
    raise ValueError(
        f"Invalid AUTHENTICATION_PROVIDER: '{_auth_provider}'. Valid values are 'Entra' or 'Keycloak'."
    )
AUTHENTICATION_PROVIDER = _auth_provider

# Azure AD / Entra Configuration
AZURE_AD_TENANT_ID = os.getenv("AZURE_AD_TENANT_ID")
AZURE_AD_CLIENT_ID = os.getenv("AZURE_AD_CLIENT_ID")
AZURE_AD_SCOPES = os.getenv("AZURE_AD_SCOPES")

# KeyCloak Configuration
KEYCLOAK_BASE_URL = os.getenv("KEYCLOAK_BASE_URL")
KEYCLOAK_REALM = os.getenv("KEYCLOAK_REALM")
KEYCLOAK_CLIENT_ID = os.getenv("KEYCLOAK_CLIENT_ID")
KEYCLOAK_CONFIDENTIAL_CLIENT_ID = os.getenv("KEYCLOAK_CONFIDENTIAL_CLIENT_ID")
KEYCLOAK_CONFIDENTIAL_CLIENT_SECRET = os.getenv("KEYCLOAK_CONFIDENTIAL_CLIENT_SECRET")

PUBLIC_STORAGE_ACCOUNT_NAME = os.getenv("PUBLIC_STORAGE_ACCOUNT_NAME")
INTERNAL_STORAGE_ACCOUNT_NAME = os.getenv("INTERNAL_STORAGE_ACCOUNT_NAME")
# Optional module-configuration endpoints, e.g. Azurite. Other containers are unaffected.
MODULE_CONFIG_STORAGE_URL = os.getenv("MODULE_CONFIG_STORAGE_URL")
MODULE_CONFIG_DEVICE_STORAGE_URL = os.getenv("MODULE_CONFIG_DEVICE_STORAGE_URL")
BLOB_SAS_TOKEN_MODULE_CONF = os.getenv("BLOB_SAS_TOKEN_MODULE_CONF")
BLOB_SAS_TOKEN_MODULE_CONF_INTERNAL = os.getenv("BLOB_SAS_TOKEN_MODULE_CONF_INTERNAL")
BLOB_SAS_TOKEN_SEMS_TEMPLATE = os.getenv("BLOB_SAS_TOKEN_SEMS_TEMPLATE")
BLOB_SAS_TOKEN_PLATFORM_CONFIG = os.getenv("BLOB_SAS_TOKEN_PLATFORM_CONFIG")
BLOB_SAS_TOKEN_TOPOLOGY = os.getenv("BLOB_SAS_TOKEN_TOPOLOGY")
BLOB_SAS_TOKEN_TEMPLATES = os.getenv("BLOB_SAS_TOKEN_TEMPLATES")

# Regex Patterns
DEVICE_SERIAL_NUMBER_PATTERN = r"(?i)^(?:eg-)?(?:fht-)?(?:e)?(\d+)$"
FIRMWARE_VERSION_PATTERN = r"^(\d+)\.(\d+)\.?(\d+)?"

# DATABASE
POSTGRES_URL = os.getenv(
    "POSTGRES_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/postgres"
)

# SEMS Bootstrap — idempotent first-time provisioning run at API startup
# Set BOOTSTRAP_ENABLED=true to opt in; disabled by default.
BOOTSTRAP_ENABLED = os.getenv("BOOTSTRAP_ENABLED", "false").lower() == "true"
BOOTSTRAP_SEMS_CONFIG_NAME = os.getenv("BOOTSTRAP_SEMS_CONFIG_NAME", "sealman-config")
BOOTSTRAP_SEMS_TEMPLATE_NAME = os.getenv(
    "BOOTSTRAP_SEMS_TEMPLATE_NAME", "sealman-template"
)
BOOTSTRAP_SEMS_DEVICE_TYPE = os.getenv("BOOTSTRAP_SEMS_DEVICE_TYPE", "Edge gateway")
# SEMS device type of devices which run the VPN container client; new devices get it while sems_edgegatewayvcc is true.
BOOTSTRAP_SEMS_VCC_DEVICE_TYPE = os.getenv("BOOTSTRAP_SEMS_VCC_DEVICE_TYPE", "Edge gateway with VPN Container Client")
# Ids of the SEMS device types; the defaults are the ids of a stock SEMS installation.
SEMS_EDGE_GATEWAY_DEVICE_TYPE_ID = int(os.getenv("SEMS_EDGE_GATEWAY_DEVICE_TYPE_ID") or 9)
SEMS_EDGE_GATEWAY_VCC_DEVICE_TYPE_ID = int(os.getenv("SEMS_EDGE_GATEWAY_VCC_DEVICE_TYPE_ID") or 10)
SEMS_VPN_CLIENT_DEVICE_TYPE_ID = int(os.getenv("SEMS_VPN_CLIENT_DEVICE_TYPE_ID") or 8)
EDGE_GATEWAY_VCC_VARIABLE = "sems_edgegatewayvcc"
# Variables which follow the SEMS device type of a device: set when it is created, never pushed to existing devices.
DEVICE_TYPE_BOUND_VARIABLES = frozenset({EDGE_GATEWAY_VCC_VARIABLE})
# SEMS device variable read by the bootstrap twig; "false" drops the azure block from the rendered config.
AZURE_IOT_EDGE_ENABLED_VARIABLE = "azure_iot_edge_enabled"
# SEMS device variables holding JSON objects; sent with SEMS variable type jsonObject so the twig receives them as arrays.
CONTAINER_REGISTRY_AUTHS_VARIABLE = "container_registry_auths"
STATIC_COMPOSE_FILES_VARIABLE = "static_compose_files"
NAT_RULES_VARIABLE = "nat_rules"
PORT_FORWARDS_VARIABLE = "port_forwards"
JSON_OBJECT_TEMPLATE_VARIABLES = frozenset({
    CONTAINER_REGISTRY_AUTHS_VARIABLE, STATIC_COMPOSE_FILES_VARIABLE, NAT_RULES_VARIABLE, PORT_FORWARDS_VARIABLE,
})
# Permanent SEMS-only device used to render the bootstrap config for the platform config check; digits only to satisfy DEVICE_SERIAL_NUMBER_PATTERN.
CONFIG_TEST_DEVICE_SERIAL = "00000000"
CONFIG_TEST_DEVICE_NAME = "platform-config-test"
# SEMS device types that receive the platform-wide variables (matched case-insensitively by name).
VARIABLE_DEVICE_TYPE_NAMES = ("Edge gateway", "Edge gateway with VPN Container Client", "qemu")
MAX_CONTAINER_REGISTRIES = 4
BOOTSTRAP_SEMS_HEALTH_TIMEOUT = int(os.getenv("BOOTSTRAP_SEMS_HEALTH_TIMEOUT", "120"))

# Identity of the base deployment manifest kept in the platform DB (not created in the IoT Hub)
BOOTSTRAP_IOTHUB_DEPLOYMENT_NAME = os.getenv(
    "BOOTSTRAP_IOTHUB_DEPLOYMENT_NAME", "seal-base-deployment"
)
BOOTSTRAP_IOTHUB_TARGET_CONDITION = os.getenv(
    "BOOTSTRAP_IOTHUB_TARGET_CONDITION", "tags.deployment='base'"
)
BOOTSTRAP_IOTHUB_PRIORITY = int(os.getenv("BOOTSTRAP_IOTHUB_PRIORITY", "99"))

# Maps SEMS variable name → value from environment.
EDGE_AGENT_IMAGE = os.getenv("EDGE_AGENT_IMAGE", "")
EDGE_HUB_IMAGE = os.getenv("EDGE_HUB_IMAGE", "")
CONTAINER_REGISTRY_ADDRESS = os.getenv("CONTAINER_REGISTRY_ADDRESS", "")
CONTAINER_REGISTRY_USERNAME = os.getenv("CONTAINER_REGISTRY_USERNAME", "")
CONTAINER_REGISTRY_PASSWORD = os.getenv("CONTAINER_REGISTRY_PASSWORD", "")
CONTAINER_REGISTRY_CREDENTIALS_ENCODED = base64.b64encode(
    f"{CONTAINER_REGISTRY_USERNAME}:{CONTAINER_REGISTRY_PASSWORD}".encode()
).decode()
DEPLOYMENT_REGISTRY_HOST = os.getenv("DEPLOYMENT_REGISTRY_HOST", "")
DEPLOYMENT_REGISTRY_USERNAME = os.getenv("DEPLOYMENT_REGISTRY_USERNAME", "")
DEPLOYMENT_REGISTRY_PASSWORD = os.getenv("DEPLOYMENT_REGISTRY_PASSWORD", "")
SEMS_DEVICE_URL = os.getenv("SEMS_DEVICE_URL", "")

SEMS_DEVICE_TEMPLATE_VARIABLES = {
    "edge_agent_image": EDGE_AGENT_IMAGE,
    "edge_hub_image": EDGE_HUB_IMAGE,
    "container_registry_address": CONTAINER_REGISTRY_ADDRESS,
    "container_registry_username": CONTAINER_REGISTRY_USERNAME,
    "container_registry_password": CONTAINER_REGISTRY_PASSWORD,
    "container_registry_credentials_encoded": CONTAINER_REGISTRY_CREDENTIALS_ENCODED,
    "sems_device_url": SEMS_DEVICE_URL,
}

# Extension system - internal (service-to-service) side app.
EXTENSIONS_ENABLED = os.getenv("EXTENSIONS_ENABLED", "true").lower() == "true"
EXTENSIONS_INTERNAL_API_HOST = os.getenv("EXTENSIONS_INTERNAL_API_HOST", "127.0.0.1")
EXTENSIONS_INTERNAL_API_PORT = int(os.getenv("EXTENSIONS_INTERNAL_API_PORT", "8500"))
EXTENSIONS_FIELD_API_HOST = os.getenv("EXTENSIONS_FIELD_API_HOST", "127.0.0.1")
EXTENSIONS_FIELD_API_PORT = int(os.getenv("EXTENSIONS_FIELD_API_PORT", "8501"))
EXTENSIONS_HTTP_UPSTREAM_ALLOWLIST = os.getenv("EXTENSIONS_HTTP_UPSTREAM_ALLOWLIST", "")
# Core permissions that an extension manifest may declare in `core_permissions`: comma-separated
# names or patterns (`device.read,device.endpoint.read`, `*.read`). Empty: none.
EXTENSIONS_GRANTABLE_PERMISSIONS = os.getenv("EXTENSIONS_GRANTABLE_PERMISSIONS", "")
# Maximum lifetime of an extension asset session (also capped by the login JWT's expiry).
EXTENSIONS_ASSET_SESSION_TTL_SECONDS = int(os.getenv("EXTENSIONS_ASSET_SESSION_TTL_SECONDS", "600"))


LAN_EDGE_TEMPLATE_VERSIONS=os.getenv("LAN_EDGE_TEMPLATE_VERSIONS", "")