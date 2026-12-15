"""Integration tests for the authenticated extension asset proxy (`/ext-ui`)."""
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, update

import auth
import constants
from db.models.extension import Extension as ExtensionModel, ExtensionUpstream
from db.models.extension_asset_session import ExtensionAssetSession
from db.models.user import User
from extensions.assets import COOKIE_NAME
from extensions.security import hash_key
from extensions.upstreams import http as http_upstream
from tests.integration.test_abac_authorization import AbacFixtures

class _Chunks(httpx.AsyncByteStream):
    def __init__(self, content: bytes):
        self._content = content

    async def __aiter__(self):
        yield self._content


def _response(status: int, content: bytes = b"", headers: dict | None = None) -> httpx.Response:
    """A genuinely streamed response; `httpx.Response(content=...)` is already consumed."""
    return httpx.Response(status, headers=headers, stream=_Chunks(content))


ORIGIN = "https://app.test"
ISSUER = "https://issuer.test"
SESSION_HEADERS = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}


@pytest.fixture(autouse=True)
def _auth_environment(monkeypatch):
    monkeypatch.setattr(constants, "CORS_ALLOWED_ORIGINS", ORIGIN)
    monkeypatch.setattr(auth, "OIDC_ISSUER", ISSUER)


@pytest.fixture
def fake_jwt_user() -> dict:
    return {
        "oid": "asset-admin-oid",
        "sub": "asset-admin-oid",
        "iss": ISSUER,
        "preferred_username": "asset-admin@test.com",
        "name": "Asset Admin",
        "roles": ["user.admin"],
    }


@pytest.fixture(autouse=True)
async def _asset_app_overrides(client):
    """The mounted asset app has its own dependency table; share the main app's overrides."""
    from extensions.assets import asset_app
    from main import app

    original = asset_app.dependency_overrides
    asset_app.dependency_overrides = app.dependency_overrides
    yield
    asset_app.dependency_overrides = original


@pytest.fixture
def upstream(monkeypatch):
    """Replaces the proxy's HTTP client with an in-process fake static server."""
    seen: list[httpx.Request] = []
    state = {"handler": None}

    def default_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("redirect.js"):
            return _response(302, headers={"Location": "http://169.254.169.254/"})
        if request.url.path.endswith("missing.js"):
            return _response(404, content=b"nope")
        if request.url.path.endswith("range.js"):
            return _response(
                206, content=b"cde", headers={"Content-Range": "bytes 2-4/10", "Content-Type": "text/javascript"}
            )
        return _response(
            200,
            content=b"export const x = 1;",
            headers={
                "Content-Type": "text/javascript",
                "Cache-Control": "public, max-age=31536000, immutable",
                "Set-Cookie": "upstream=1",
                "ETag": '"abc"',
            },
        )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return (state["handler"] or default_handler)(request)

    monkeypatch.setattr(
        http_upstream, "_asset_client", httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    )
    handler.seen = seen
    handler.state = state
    return handler


def _cookie_value(response: httpx.Response) -> str:
    jar = SimpleCookie()
    jar.load(response.headers["set-cookie"])
    return jar[COOKIE_NAME].value


async def _insert_extension(db_session, ui_extra=None, enabled=True, with_upstream=True) -> str:
    """`ui_extra` holds ui-upstream fields (e.g. required_action)."""
    name = f"asset_{uuid4().hex[:8]}"
    ui = {
        "contractVersion": 1,
        "contributions": [{"target": "device", "placement": "tab", "module": "./Tab", "label": "Tab"}],
    }
    extension = ExtensionModel(name=name, description="", schema_version=1, enabled=enabled, ui=ui)
    db_session.add(extension)
    await db_session.flush()
    if with_upstream:
        db_session.add(
            ExtensionUpstream(
                extension_id=extension.id, key="ui", type="ui", base_url="http://localhost:9100",
                entry=f"/ext-ui/{name}/remoteEntry.js", remote_name=f"r{uuid4().hex[:8]}",
                health_path=f"/ext-ui/{name}/remoteEntry.js", **(ui_extra or {}),
            )
        )
    await db_session.commit()
    return name


async def _login(client, headers=None, cookie=None) -> httpx.Response:
    request_headers = {**SESSION_HEADERS, **(headers or {})}
    if cookie:
        request_headers["Cookie"] = f"{COOKIE_NAME}={cookie}"
    return await client.post("/ext-ui/_session", headers=request_headers)


def _with_cookie(cookie: str, **extra) -> dict:
    return {"Cookie": f"{COOKIE_NAME}={cookie}", **extra}


class TestSessionEndpoint:
    async def test_origin_is_required_and_checked(self, client):
        assert (await client.post("/ext-ui/_session")).status_code == 403
        assert (await client.post("/ext-ui/_session", headers={"Origin": "https://evil.test"})).status_code == 403
        cross_site = {"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"}
        assert (await client.post("/ext-ui/_session", headers=cross_site)).status_code == 403
        assert (await client.delete("/ext-ui/_session", headers={"Origin": "https://evil.test"})).status_code == 403

    async def test_cookie_attributes_and_no_secret_in_body_or_storage(self, client, db_session):
        response = await _login(client)
        assert response.status_code == 200
        secret = _cookie_value(response)
        raw = response.headers["set-cookie"].lower()
        for attribute in ("httponly", "secure", "samesite=lax", "path=/ext-ui/"):
            assert attribute in raw
        assert "domain" not in raw
        assert secret not in response.text
        body = response.json()
        assert set(body) == {"user_id", "issuer", "expires_at", "server_time"}
        assert response.headers["cache-control"] == "no-store"
        rows = (await db_session.execute(select(ExtensionAssetSession))).scalars().all()
        assert [row.secret_hash for row in rows] == [hash_key(secret)]
        assert secret != rows[0].secret_hash

    async def test_expiry_is_capped_by_the_jwt(self, client, fake_jwt_user):
        fake_jwt_user["exp"] = int((datetime.now(timezone.utc) + timedelta(seconds=90)).timestamp())
        body = (await _login(client)).json()
        remaining = datetime.fromisoformat(body["expires_at"]) - datetime.fromisoformat(body["server_time"])
        assert timedelta(seconds=80) < remaining <= timedelta(seconds=90)

    async def test_renewal_reuses_the_cookie_and_does_not_add_rows(self, client, db_session):
        first = await _login(client)
        secret = _cookie_value(first)
        second = await _login(client, cookie=secret)
        assert _cookie_value(second) == secret
        assert len((await db_session.execute(select(ExtensionAssetSession))).scalars().all()) == 1

    async def test_other_identity_never_inherits_a_session(self, client, db_session, fake_jwt_user):
        secret = _cookie_value(await _login(client))
        fake_jwt_user.update(oid="asset-other-oid", sub="asset-other-oid", roles=[])
        renewed = await _login(client, cookie=secret)
        assert _cookie_value(renewed) != secret
        old = (
            await db_session.execute(select(ExtensionAssetSession).where(ExtensionAssetSession.secret_hash == hash_key(secret)))
        ).scalar_one()
        assert old.revoked_at is not None

    async def test_revoked_session_is_terminal_and_logout_is_idempotent(self, client, db_session):
        secret = _cookie_value(await _login(client))
        for _ in range(2):
            deleted = await client.delete("/ext-ui/_session", headers={**SESSION_HEADERS, "Cookie": f"{COOKIE_NAME}={secret}"})
            assert deleted.status_code == 204
            expired = deleted.headers["set-cookie"].lower()
            assert "path=/ext-ui/" in expired and "max-age=0" in expired
        renewed = await _login(client, cookie=secret)
        assert _cookie_value(renewed) != secret
        old = (
            await db_session.execute(select(ExtensionAssetSession).where(ExtensionAssetSession.secret_hash == hash_key(secret)))
        ).scalar_one()
        assert old.revoked_at is not None
        assert (await client.delete("/ext-ui/_session", headers=SESSION_HEADERS)).status_code == 204


class TestAssetDelivery:
    @pytest.mark.parametrize("site", ["cross-site", "same-site"])
    async def test_rejects_browser_requests_from_other_sites_before_any_lookup(self, client, db_session, upstream, site):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))
        response = await client.get(
            f"/ext-ui/{name}/remoteEntry.js", headers=_with_cookie(secret, **{"Sec-Fetch-Site": site})
        )
        assert response.status_code == 403
        assert response.headers["cache-control"] == "no-store"
        assert upstream.seen == []

    @pytest.mark.parametrize("site", ["same-origin", "none", None])
    async def test_allows_same_origin_direct_and_clients_without_fetch_metadata(self, client, db_session, upstream, site):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))
        extra = {} if site is None else {"Sec-Fetch-Site": site}
        response = await client.get(f"/ext-ui/{name}/remoteEntry.js", headers=_with_cookie(secret, **extra))
        assert response.status_code == 200

    async def test_requires_a_valid_session(self, client, db_session, upstream):
        name = await _insert_extension(db_session)
        assert (await client.get(f"/ext-ui/{name}/remoteEntry.js")).status_code == 401
        assert (await client.get(f"/ext-ui/{name}/remoteEntry.js", headers=_with_cookie("bogus"))).status_code == 401
        assert upstream.seen == []

    async def test_streams_asset_without_leaking_credentials_or_upstream_policy(self, client, db_session, upstream):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))
        response = await client.get(
            f"/ext-ui/{name}/assets/chunk-1.js?v=3",
            headers=_with_cookie(secret, Authorization="Bearer should-not-forward", Range="bytes=0-3"),
        )
        assert response.status_code == 200
        assert response.content == b"export const x = 1;"
        assert response.headers["content-type"] == "text/javascript"
        assert response.headers["cache-control"] == "no-store"
        assert "set-cookie" not in response.headers and "location" not in response.headers
        (forwarded,) = upstream.seen
        assert forwarded.url.path == f"/ext-ui/{name}/assets/chunk-1.js"
        assert forwarded.url.query == b"v=3"
        assert forwarded.headers["range"] == "bytes=0-3"
        assert "cookie" not in forwarded.headers and "authorization" not in forwarded.headers
        assert not any(header.startswith("x-sealman") or header.startswith("x-forwarded") for header in forwarded.headers)

    async def test_head_range_and_upstream_statuses(self, client, db_session, upstream):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))
        head = await client.head(f"/ext-ui/{name}/a.js", headers=_with_cookie(secret))
        assert head.status_code == 200 and head.content == b""
        ranged = await client.get(f"/ext-ui/{name}/range.js", headers=_with_cookie(secret, Range="bytes=2-4"))
        assert ranged.status_code == 206 and ranged.headers["content-range"] == "bytes 2-4/10"
        assert (await client.get(f"/ext-ui/{name}/missing.js", headers=_with_cookie(secret))).status_code == 404
        redirect = await client.get(f"/ext-ui/{name}/redirect.js", headers=_with_cookie(secret))
        assert redirect.status_code == 502 and "location" not in redirect.headers
        assert redirect.headers["cache-control"] == "no-store"

    async def test_conditional_request_passes_through_after_authentication(self, client, db_session, upstream):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))
        upstream.state["handler"] = lambda request: _response(304, headers={"ETag": '"abc"'})
        response = await client.get(f"/ext-ui/{name}/a.js", headers=_with_cookie(secret, **{"If-None-Match": '"abc"'}))
        assert response.status_code == 304 and response.headers["cache-control"] == "no-store"
        assert upstream.seen[0].headers["if-none-match"] == '"abc"'

    @pytest.mark.parametrize(
        "path",
        [
            "%2e%2e/secret.js",
            "assets/%2E%2E/secret.js",
            "assets%2f..%2fsecret.js",
            "assets%5csecret.js",
            "%252e%252e/secret.js",
            "assets//secret.js",
            "assets/%00.js",
            "assets/a;b.js",
            "assets\\secret.js",
        ],
    )
    async def test_ambiguous_paths_are_rejected(self, client, db_session, upstream, path):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))
        response = await client.get(f"/ext-ui/{name}/{path}", headers=_with_cookie(secret))
        assert response.status_code in (400, 404)
        assert upstream.seen == []

    async def test_query_cannot_carry_tokens_or_upstream_urls(self, client, db_session, upstream):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))
        for query in ("access_token=x", "url=http://evil.test", "upstream=http://evil.test"):
            response = await client.get(f"/ext-ui/{name}/a.js?{query}", headers=_with_cookie(secret))
            assert response.status_code == 400
        assert upstream.seen == []

    async def test_unknown_disabled_or_ui_less_extensions_are_404(self, client, db_session, upstream):
        secret = _cookie_value(await _login(client))
        disabled = await _insert_extension(db_session, enabled=False)
        no_upstream = await _insert_extension(db_session, with_upstream=False)
        for name in ("does_not_exist", "_session", disabled, no_upstream):
            response = await client.get(f"/ext-ui/{name}/remoteEntry.js", headers=_with_cookie(secret))
            assert response.status_code == 404, name
        assert upstream.seen == []

    async def test_expired_revoked_deleted_user_and_issuer_mismatch(self, client, db_session, upstream, monkeypatch):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))
        url = f"/ext-ui/{name}/a.js"
        assert (await client.get(url, headers=_with_cookie(secret))).status_code == 200

        monkeypatch.setattr(auth, "OIDC_ISSUER", "https://other-issuer.test")
        assert (await client.get(url, headers=_with_cookie(secret))).status_code == 401
        monkeypatch.setattr(auth, "OIDC_ISSUER", ISSUER)

        await db_session.execute(
            update(ExtensionAssetSession).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        assert (await client.get(url, headers=_with_cookie(secret))).status_code == 401
        await db_session.execute(
            update(ExtensionAssetSession).values(expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))
        )
        assert (await client.get(url, headers=_with_cookie(secret))).status_code == 200

        await client.delete("/ext-ui/_session", headers=_with_cookie(secret, **SESSION_HEADERS))
        assert (await client.get(url, headers=_with_cookie(secret))).status_code == 401

    async def test_deleted_user_loses_access(self, client, db_session, upstream):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))
        await db_session.execute(User.__table__.delete().where(User.id == "asset-admin-oid"))
        assert (await client.get(f"/ext-ui/{name}/a.js", headers=_with_cookie(secret))).status_code == 401

    async def test_disable_and_ui_removal_apply_to_the_next_request(self, client, db_session, upstream):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))
        url = f"/ext-ui/{name}/a.js"
        assert (await client.get(url, headers=_with_cookie(secret))).status_code == 200
        assert (await client.post(f"/extensions/{name}/disable")).status_code == 200
        assert (await client.get(url, headers=_with_cookie(secret))).status_code == 404

    async def test_upstream_failures_keep_their_distinction(self, client, db_session, upstream):
        name = await _insert_extension(db_session)
        secret = _cookie_value(await _login(client))

        def refuse(request):
            raise httpx.ConnectError("down")

        def slow(request):
            raise httpx.ReadTimeout("slow")

        for handler, status in ((refuse, 502), (slow, 504)):
            upstream.state["handler"] = handler
            response = await client.get(f"/ext-ui/{name}/a.js", headers=_with_cookie(secret))
            assert response.status_code == status
            assert response.headers["cache-control"] == "no-store"


class TestBundlePermission:
    @pytest.fixture
    def fake_jwt_user(self):
        return {
            "oid": "asset-plain-oid",
            "sub": "asset-plain-oid",
            "iss": ISSUER,
            "preferred_username": "asset-plain@test.com",
            "name": "Asset Plain",
            "roles": [],
        }

    async def test_any_signed_in_user_by_default_and_permission_when_configured(self, client, db_session, upstream):
        from db.registry import repo_registry
        from db.repos.role import RoleRepository

        world = await AbacFixtures(db_session).setup(
            users={"plain": "asset-plain-oid"},
            roles={"reader": ["device.read"]},
            teams={"t": {"roles": ["reader"], "users": ["plain"]}},
        )
        roles = repo_registry.get(RoleRepository)(db_session)
        open_name = await _insert_extension(db_session)
        gated_name = await _insert_extension(db_session, ui_extra={"required_action": "device.metadata.write"})
        secret = _cookie_value(await _login(client))
        gated_url = f"/ext-ui/{gated_name}/a.js"
        assert (await client.get(f"/ext-ui/{open_name}/a.js", headers=_with_cookie(secret))).status_code == 200
        assert (await client.get(gated_url, headers=_with_cookie(secret))).status_code == 404
        listed = [entry["name"] for entry in (await client.get("/extensions/ui")).json()]
        assert open_name in listed and gated_name not in listed

        await roles.add_actions_to_role(world.roles["reader"], ["device.metadata.write"])
        assert (await client.get(gated_url, headers=_with_cookie(secret))).status_code == 200
        listed = [entry["name"] for entry in (await client.get("/extensions/ui")).json()]
        assert gated_name in listed

        # Removing the grant is observed by the very next request, with the same session.
        await roles.remove_action_from_role(world.roles["reader"], "device.metadata.write")
        assert (await client.get(gated_url, headers=_with_cookie(secret))).status_code == 404
