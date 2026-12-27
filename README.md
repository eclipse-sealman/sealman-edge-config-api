# Edge Config API

A FastAPI service for managing IoT Edge device module configurations via IoT Hub module twins and Azure Blob Storage. It exposes a REST API consumed by the Edge Config UI and third-party applications to push configuration files to edge devices asynchronously.

## Prerequisites

- Python 3.13+
- Running PostgreSQL instance (see [Database Setup](doc/database.md))
- Authentication provider configured (Entra ID or Keycloak — see [Authentication](doc/authentication.md))

Create a `.env` file and fill in the required values before starting:

```bash
cp .env.example .env   # adjust IOT_HUB_NAME, SAS_TOKEN, POSTGRES_URL, auth variables, …
```

## Run locally

### 1. Create and activate a virtual environment

**Windows**
```powershell
python -m venv .venv
.venv\Scripts\activate
```

**Linux / macOS**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install dependencies

**For local development** (includes testing tools):
```bash
pip install -r requirements-dev.txt
```

**For production** (runtime dependencies only):
```bash
pip install -r requirements.txt
```

### 3. Start the server

**Option A — uvicorn**
```bash
python -m uvicorn main:app --host localhost --port 5000
```

**Option B — dev server** (host `localhost`, port `5000`)
```bash
python main.py
```

OpenAPI docs: <http://localhost:5000/docs>

## Device passwords

Password management is a core API, independent of SmartEMS configuration routes.
It still uses SEMS for live secret metadata and renewal requests.

| Route | Device-scoped permission | Result |
|---|---|---|
| `GET /{device}/password/info` | `device.read` | Existing secret metadata plus nullable `renewalTask` |
| `POST /{device}/password/request` | `device.password.read` | `id`, `secretValue`, nullable `renewalTask` |
| `POST /{device}/password/renew` | `device.password.write` | `{"requestAccepted": true}` |

Password management is exposed only through the core routes above. Password
responses, including errors, use `Cache-Control: no-store`. Clients must not
persist revealed passwords.

Sealman permission denials return HTTP 403. SEMS errors during password information,
reveal or manual renewal requests return HTTP 502 with a sanitized, operation-specific
`message`, so clients can offer retry instead of treating an upstream refusal as a
missing Sealman permission. Scheduled workers retain the upstream status in their
sanitized retry diagnostics.

Revealing a password automatically schedules a one-time renewal at **23:59:59 UTC
today before 23:00 UTC, or tomorrow at/after 23:00 UTC**. Before 23:00, an existing
pending task is retained; at/after 23:00 it is canceled and replaced. When SEMS
already reports `forceRenewal: true`, revealing does not schedule another task.
Manual renewal cancels scheduled tasks only after SEMS accepts the request (or
already reports a pending renewal); failures leave them intact.

`renewalTask` contains `taskId`, `scheduledTime`, `status`, `errorCount`,
`latestError`, `createdAt`, and `updatedAt`. Times are UTC ISO-8601 strings.
It selects the pending task if present, otherwise the most recently created task.
Statuses are `Pending`, `Canceled`, `Completed`, and `Error`. **`Completed` means
the scheduled renewal request was accepted/already pending in SEMS, not that the
device rotated its password.** Likewise, `requestAccepted` is not rotation
confirmation. `forceRenewal` and secret timestamps are refreshed from SEMS;
`updatedAt` alone is not reliable proof of rotation. Refresh info after actions.
Five failed worker attempts mark a task `Error`; errors exposed to clients are
generic and never include raw historical upstream responses. No configurable
schedule, recurrence, or rotation confirmation tracking is provided.

Workers retain their existing 30-minute polling cadence, so the scheduled time
is a due time, not an exact execution guarantee. Device-row database locks
serialize reveals, manual renewal and worker requests across processes; workers
recheck pending status after locking. Each due task uses a separate database
session, so a lock or persistence failure for one device is logged without
skipping the remaining due devices or completed-task cleanup.
After an upstream failure, the task's failure count and `next_attempt_at` are
saved together under the device lock. Selection and the post-lock recheck both
require this retry time to have arrived, so competing workers cannot immediately
consume the remaining attempts. Retries become eligible 30 minutes after failure
and run on a subsequent worker pass; the original `scheduled_time` is unchanged.
Existing tasks with no retry time remain eligible when due. Terminal tasks have
no next attempt. Deploy the migration before the new worker code and update all
worker replicas: older code does not enforce retry timing.
No in-memory claims or new tracking table
are used. The migration preserves all tasks, cancels duplicate pending rows
while retaining the earliest deadline, and enforces one pending task per device
with a partial unique index. A process failure releases its database lock; as
with any external request, a crash between SEMS acceptance and local commit can
require a retry (the worker first checks SEMS `forceRenewal`).

## Device field defaults

Device defaults initialize stored metadata; they are not substituted on reads.
Creation fills absent fields from the device type's effective defaults before validation
and scope evaluation. Fields from the `default` type still apply to other types, with
type-specific definitions taking precedence.

Adding a field with a default, or assigning its first default, fills only absent keys on
devices of the affected types, in the same transaction as the type edit. Existing values
(including explicit null, false, zero, and empty strings) are preserved. Changing an
existing default affects only future devices. Removing defaults/definitions does not
erase stored metadata, and clearing an optional device value does not reapply a default.
A device's type is assigned at creation and cannot be changed afterwards; editing the
type definition remains supported.

Type edits validate the final effective field definitions under lock, before backfilling
or committing. Backfill rejects non-object metadata on affected device types and aborts
without committing partial changes.

For legacy imports or existing devices with unstored defaults, use the
[explicit cutover backfill](scripts/README.md#device-defaults-cutover-backfill).
There is no automatic startup data migration.

## Endpoint and service defaults

Endpoint/service scalar defaults now follow the same persisted lifecycle: creation fills
missing keys before validation; adding a defaulted field or its first default backfills
only missing keys on instances of that type. Explicit null, false, zero and empty strings
are preserved. Changing a default does not overwrite existing data. Sending
`{"default": null}` in a field-definition PATCH removes its default without deleting stored
values. Ordinary instance PATCHes never refill cleared scalar keys, and reads/search return
stored values without substituting defaults.

Endpoint list fields keep their existing JSONB representation; no new table is required.
Defaults belong to scalar columns, not to the list itself. Endpoint creation and new rows
initialize missing column values. Existing-row updates replace the submitted list but do
not refill missing/null cells; retain row IDs to identify existing rows. Introducing a
column's first default backfills missing cells in existing rows, preserving row IDs, order
and custom properties. Defaults never create lists or rows. Endpoint retyping initializes
missing fields/cells using the target schema, preserving existing values/custom data and
explicit clears (`null`); incompatible retained data is still rejected.

Type edits/backfills lock schemas before instances and commit atomically. Malformed legacy
data in affected fields aborts the backfill rather than being silently normalized. Persisted
default IPs/ports become actual configured network identities, just like explicit values;
unconfigured type defaults remain scan suggestions.

Before deploying this read-behavior change over existing data, use the dry-run
[asset cutover backfill](scripts/README.md#endpoint-and-service-defaults-cutover-backfill),
then explicitly apply it with writes paused. Missing historical values cannot distinguish
never-initialized data from previously cleared keys; review that policy before applying.
There is no automatic startup backfill or stored-value clearing utility.

## Extension system side apps

Alongside the public app, the extension system starts two additional,
independent fastapi apps:

- **internal** (`EXTENSIONS_INTERNAL_API_HOST`/`PORT`, default `127.0.0.1:8500`):
  service-to-service routes, authenticated with `X-Internal-Key`. An extension also calls
  the core API here, under the prefix `/core` (for example `GET /core/devices/with-data`),
  with the same key. See "Extension calls to core" below.
- **field ingress** (`EXTENSIONS_FIELD_API_HOST`/`PORT`, default `127.0.0.1:8501`):
  `device` routes called by edge modules, authenticated with a per-extension,
  per-device `X-Device-Key` (issued via `POST /extensions/{name}/device-keys`).
  Sealman resolves the device from the key and forwards it to the upstream as a
  trusted `X-Device-Id`. Expose this port only to the device network path.

Extension details expose initial internal-key issuance and latest rotation timestamps
when known. Device-key listings include UUIDs, optional labels/descriptions and
revocation history, never secrets or hashes. Reissuing atomically revokes the previous
key: only one key per extension/device is active. Revoke a specific record through
`DELETE /extensions/{name}/device-keys/by-id/{key_id}`; the existing device-based
revoke route remains supported. Revoked credentials are rejected immediately.
History is removed with its owning device or extension.

### Extension calls to core

An extension does not need a service account in the identity provider to call core. Its
manifest declares the core permissions it needs:

```json
"core_permissions": ["device.read", "device.endpoint.read"]
```

On the internal app, the extension's `X-Internal-Key` replaces the user token, and the
usual permission checks run with the declared permissions. A missing or unknown key, or
a disabled extension, gets 401. A permission that the manifest does not declare gets 403.
A key rotation, a disable, or a manifest replace takes effect on the next call.

`PUT /extensions/{name}` without the `core_permissions` field keeps the stored permissions, so a
client that does not know the field cannot remove them by accident. To remove all permissions,
send `"core_permissions": []`.

- All core routers (`CORE_ROUTERS` in `main.py`) are mounted under `/core`, but only the
  routes that have a permission check. The `/extensions` management API is not mounted.
- The operator of the installation sets the limit with `EXTENSIONS_GRANTABLE_PERMISSIONS`: a
  comma-separated list of core permission names or patterns, for example
  `device.read,device.endpoint.read` or `*.read`. The default is empty: no manifest can declare
  a core permission. A manifest with a permission outside the limit gets 422.
  `GET /extensions/core-permissions` lists what the limit permits.
- The limit also applies at each call. If the operator removes a permission from the setting,
  extensions lose it at the next start of the API, without a new manifest.
- The setting is the only gate: a permission in it opens every core route that checks that
  permission, on all devices. Prefer read permissions. A write permission lets a key change
  data, `device.password.read` returns device passwords, and `platform.authorization.write`
  lets a key give permissions to users.
- An extension is never an administrator, has no device scope (it sees all devices), and
  has no user row. Audit entries name it `extension:<name>`.
- `X-Internal-Key` is ignored on the public app and on the field-ingress app.
- An extension's own `internal` routes must not be under `/core`.

Set `EXTENSIONS_ENABLED=false` to disable extensions completely. The
`/extensions` management API and the `/ext-ui` asset application are not registered,
persisted routes and fetched schemas are not hydrated/refreshed, asset sessions are not
issued or cleaned up, and the internal side app is not started. Persisted data is
left untouched and becomes active again when the subsystem is re-enabled.

The loopback default only serves callers in the same network namespace. A container
deployment that requires other containers to call this app must explicitly set
`EXTENSIONS_INTERNAL_API_HOST=0.0.0.0`. **Never publish port 8500 publicly or add an
external reverse-proxy/ingress rule for it.** When binding beyond loopback, enforce
isolation with a dedicated internal network, firewall rules, or `NetworkPolicy`;
application keys are not a substitute for network isolation.

**Run the API only as a single process when extensions are enabled.** Mounted extension
routes live in one process's memory: register/enable/disable/replace/delete only take
effect in the process that handled the request (others catch up on restart), and only
one process can bind the internal port. Do not use `--workers`/`WEB_CONCURRENCY` > 1 or
multiple replicas.


## Extension UI assets (`/ext-ui`)

Extension UIs (Module Federation bundles) are delivered through this API, never directly from the
extension. One generic rule on the **app host** sends `/ext-ui/` (no per-extension route, no prefix
stripping) to the API; a dedicated mounted application, with its own authentication, serves it:

| Method | Path | Authentication | Result |
|---|---|---|---|
| `POST` | `/ext-ui/_session` | bearer JWT + an `Origin` listed in `CORS_ALLOWED_ORIGINS` | creates or renews the asset session, `Set-Cookie`, metadata only in the body |
| `DELETE` | `/ext-ui/_session` | session cookie + allowed `Origin` | revokes the session, expires the cookie (idempotent) |
| `GET`, `HEAD` | `/ext-ui/{name}/{path}` | session cookie | authorizes and streams one file from the extension's UI upstream |

- **Session.** A random secret in a `Secure`, `HttpOnly`, `SameSite=Lax`, host-only, `Path=/ext-ui/` cookie
  (`sealman_ext_assets`). Only its SHA-256 hash is stored (`extension_asset_sessions`, with user, issuer and
  expiry). No JWT, refresh token or permission snapshot is stored. Lifetime: `EXTENSIONS_ASSET_SESSION_TTL_SECONDS`
  (default 600), never beyond the creating JWT. Renewing keeps the cookie value; a revoked session is terminal;
  another identity presenting the cookie gets a new session and the old one is revoked. Expired and revoked rows
  are removed by a periodic cleanup, but expiry is enforced on every request regardless.
- **Every request** re-checks the user, session expiry/revocation, token issuer, extension enabled and
  the bundle permission (`required_action` of the `ui` upstream; none = any signed-in user, evaluated without a device like UI
  discovery). It does not use the in-memory route table or the last health result. Ordinary API routes ignore the cookie.
  Asset reads also reject browser requests whose `Sec-Fetch-Site` is `cross-site` or `same-site` (403); `same-origin`,
  `none` and requests without the header are accepted. Session creation and revocation additionally require an allowed `Origin`.
- **Proxy.** The upstream comes only from the stored upstream of type `ui` (within
  `EXTENSIONS_HTTP_UPSTREAM_ALLOWLIST`, base URL without a path; columns `entry`, `remote_name`, `required_action` on
  `extension_upstreams`). A permission-gated UI answers `404`, like an unknown one, so statuses do not reveal it. The request path is forwarded unchanged under
  `/ext-ui/<name>/`; ambiguous paths (encoded separators or dots, `..`, `//`, `;`, backslashes, control characters)
  and token/URL-like query names are rejected, not normalized. Cookies, `Authorization`, internal/device keys and
  forwarded/identity headers are never sent to the static server; upstream `Set-Cookie` and `Location` are never
  returned; redirects become `502`. Bodies are streamed unbuffered with ranges and `HEAD`. Responses (and errors) are
  `Cache-Control: no-store`. The asset client accepts no cookies.
- **Registration.** The UI bundle is declared by one upstream of type `ui` (`base_url`, `entry` under
  `/ext-ui/<extension name>/`, `remote_name` unique across extensions, optional `required_action`, `health_path`
  defaulting to `entry`); routes cannot target it. The `ui` section holds only `contractVersion` and `contributions`
  and needs a `ui` upstream. The extension name must be one safe path segment (`_`-prefixed names are reserved).
  `schema_version` stays `1`. Non-UI routes keep working.
- **Health.** `POST /extensions/{name}/health-check` probes each upstream directly (no cookie). The `ui` upstream probes its entry file by default; a `2xx` entry means "reachable", not "valid bundle".

**Routing and deployment.**

- Local (API on the host): the platform's Traefik service carries the generic router
  `Host(app.<domain>) && PathPrefix(/ext-ui/)` → `backend-dev@file` with `priority=200` and no StripPrefix. The host-run
  API reaches extension UI servers on loopback ports (`127.0.0.1:<port>`, allowlisted by `localhost:*`); never publish
  them on all interfaces. A containerized API is reached by the same router through its own service.
- Kubernetes: one `/ext-ui/` rule on the app host to the API Service. Private ClusterIP Services for extensions, no
  public extension ingress, LoadBalancer or NodePort. A `NetworkPolicy` should allow ingress to each extension from the
  API pods only (and the API's egress and DNS); confirm the CNI enforces it. Add only the extension host:port to the
  allowlist. The same-origin assets need no CORS entries. Do not route ports 8500/8501.
- Sessions are database-backed but extension routes remain single-process (see above).
- Rollback: do not restore anonymous direct delivery. Disable the extension UIs until API, app and manifests are
  compatible again; the additive `extension_asset_sessions` table can stay unused.

## Further documentation

| Topic | File |
|---|---|
| Architecture & module config mechanism | [doc/architecture.md](doc/architecture.md) |
| Authentication (Entra ID / Keycloak) | [doc/authentication.md](doc/authentication.md) |
| Authorization (actions, teams, scopes, extension keys) | [doc/authorization.md](doc/authorization.md) |
| Database setup & migrations | [doc/database.md](doc/database.md) |
| Running tests & coverage | [doc/testing.md](doc/testing.md) |
| Device discovery (IoT Hub scan, settings, failure list) | [doc/device_discovery.md](doc/device_discovery.md) |
