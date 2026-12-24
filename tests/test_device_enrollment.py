import asyncio
import re
from base64 import urlsafe_b64encode
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from memento import postgres as postgres_module
from memento.__main__ import build_http_app
from memento.config import ConfigurationError, Settings
from memento.device_store import DeviceStore, secret_digest
from memento.http_guard import SecureHttpGuard
from memento.identity import Identity
from memento.models import ListProjectsInput, SaveMemory
from memento.postgres import PostgresDatabase
from memento.services.access import AccessService, grant_project
from memento.services.memory import MemoryService
from scripts.smoke_test import call

ORIGIN = "https://memento.example.test"
RESOURCE = f"{ORIGIN}/mcp"
CALLBACK = "http://127.0.0.1:18743/callback"
ADMIN = "/admin/devices"
BROWSER = {"Origin": ORIGIN}
ADMIN_SECRET = "synthetic-admin-secret-only-for-tests-032"


def settings_env(tmp_path: Path, dsn: str) -> dict[str, str]:
    password_file = tmp_path / "admin"
    password_file.write_text(ADMIN_SECRET)
    certificate, key = tmp_path / "tls.pem", tmp_path / "tls.key"
    certificate.touch()
    key.touch()
    return {
        "MEMENTO_POSTGRES_DSN": dsn,
        "MEMENTO_PUBLIC_RESOURCE": RESOURCE,
        "MEMENTO_ADMIN_PASSWORD_FILE": str(password_file),
        "MEMENTO_TLS_CERT": str(certificate),
        "MEMENTO_TLS_KEY": str(key),
    }


def test_public_mode_fails_closed_without_its_required_settings(tmp_path: Path) -> None:
    env = settings_env(tmp_path, "host=localhost")
    assert Settings.from_env(env).public is not None
    for variable in (
        "MEMENTO_POSTGRES_DSN",
        "MEMENTO_ADMIN_PASSWORD_FILE",
        "MEMENTO_TLS_KEY",
    ):
        with pytest.raises(ConfigurationError):
            Settings.from_env({key: value for key, value in env.items() if key != variable})
    for invalid in (
        {"MEMENTO_PUBLIC_RESOURCE": "http://memento.example.test/mcp"},
        {"MEMENTO_PUBLIC_RESOURCE": "https://memento.example.test/other"},
        {"MEMENTO_TAILNET_IP": "100.64.0.1"},
        {"MEMENTO_OAUTH_ISSUER": ORIGIN},
    ):
        with pytest.raises(ConfigurationError):
            Settings.from_env(env | invalid)
    Path(env["MEMENTO_ADMIN_PASSWORD_FILE"]).write_text("short")
    with pytest.raises(ConfigurationError, match="admin secret"):
        Settings.from_env(env)


@pytest.fixture
def browser(postgres, postgres_dsn: str, tmp_path: Path):
    app = build_http_app(Settings.from_env(settings_env(tmp_path, postgres_dsn)), postgres)
    assert isinstance(app, SecureHttpGuard)

    @asynccontextmanager
    async def running():
        async with app.app.router.lifespan_context(app.app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app), base_url=ORIGIN, follow_redirects=False
            ) as http:
                yield http

    return running()


async def admin_sign_in(http: httpx2.AsyncClient) -> None:
    page = await http.get(ADMIN)
    assert page.status_code == 200
    assert page.headers["referrer-policy"] == "same-origin"
    assert 'href="/admin/devices/panel.css"' in page.text
    assert "style-src 'self'" in page.headers["content-security-policy"]
    style = await http.get(ADMIN + "/panel.css")
    assert style.status_code == 200
    assert style.headers["content-type"].startswith("text/css")
    before = await http.post(
        ADMIN + "/invite", headers=BROWSER, data={"id": uuid4().hex, "grants": "alpha:writer"}
    )
    assert before.status_code == 401
    response = await http.post(ADMIN + "/login", headers=BROWSER, data={"password": ADMIN_SECRET})
    assert response.status_code == 303
    cookie = response.headers["set-cookie"].lower()
    assert all(
        field in cookie
        for field in ("__host-memento-admin", "secure", "httponly", "samesite=strict")
    )


async def invite(http: httpx2.AsyncClient, grants: str = "", **fields: str) -> str:
    invitation = {"id": uuid4().hex, "grants": grants, **fields}
    response = await http.post(ADMIN + "/invite", headers=BROWSER, data=invitation)
    assert response.status_code == 201, response.text
    replay = await http.post(ADMIN + "/invite", headers=BROWSER, data=invitation)
    assert replay.status_code == 409
    assert 'src="/admin/devices/panel.js"' in response.text
    assert "script-src 'self'" in response.headers["content-security-policy"]
    script = await http.get(ADMIN + "/panel.js")
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    match = re.search(r'<code id="invitation-code">([A-Za-z0-9_-]{32})</code>', response.text)
    assert match is not None
    return match[1]


async def register(
    http: httpx2.AsyncClient, *, name: str = "Codex", callback: str = CALLBACK
) -> httpx2.Response:
    return await http.post(
        "/register",
        json={
            "redirect_uris": [callback],
            "client_name": name,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )


def authorize_params(client_id: str, verifier: str) -> dict[str, str]:
    challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
    return {
        "client_id": client_id,
        "response_type": "code",
        "scope": "memento",
        "redirect_uri": CALLBACK,
        "state": "test-client-state",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "resource": RESOURCE,
    }


async def pending(http: httpx2.AsyncClient, name: str = "Codex") -> tuple[str, str, str]:
    registration = await register(http, name=name)
    assert registration.status_code == 201, registration.text
    assert "client_secret" not in registration.json()
    client_id = registration.json()["client_id"]
    verifier = token_urlsafe(32)
    request = await http.get("/authorize", params=authorize_params(client_id, verifier))
    assert request.status_code in (302, 303), request.text
    location = request.headers["location"]
    assert urlsplit(location).path == "/enroll", location
    handle = parse_qs(urlsplit(location).query)["request"][0]
    page = await http.get(location)
    assert page.status_code == 200
    assert "Invitation code" in page.text
    assert page.headers["referrer-policy"] == "same-origin"
    return client_id, verifier, handle


async def enroll(
    http: httpx2.AsyncClient,
    handle: str,
    code: str,
    *,
    name: str = "Work laptop",
) -> httpx2.Response:
    return await http.post(
        "/enroll",
        headers=BROWSER,
        data={"request": handle, "invite": code, "name": name},
    )


def callback_code(response: httpx2.Response) -> str:
    assert response.status_code == 303, response.text
    callback = urlsplit(response.headers["location"])
    assert callback._replace(query="").geturl() == CALLBACK
    values = parse_qs(callback.query)
    assert values["state"] == ["test-client-state"]
    assert values["iss"] == [ORIGIN + "/"]
    return values["code"][0]


async def exchange(
    http: httpx2.AsyncClient, client_id: str, verifier: str, code: str
) -> httpx2.Response:
    return await http.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": verifier,
            "resource": RESOURCE,
        },
    )


async def refresh(http: httpx2.AsyncClient, client_id: str, token: str) -> httpx2.Response:
    return await http.post(
        "/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": token,
        },
    )


@asynccontextmanager
async def authorized_client(http: httpx2.AsyncClient, access_token: str):
    http.headers["Authorization"] = f"Bearer {access_token}"
    try:
        async with streamable_http_client(RESOURCE, http_client=http) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session
    finally:
        del http.headers["Authorization"]


async def valid_projects(http: httpx2.AsyncClient, access_token: str) -> list[str]:
    async with authorized_client(http, access_token) as session:
        return [entry["slug"] for entry in (await call(session, "list_projects"))["projects"]]


async def test_public_invitation_uses_native_oauth_and_revokes_only_its_device(browser) -> None:
    async with browser as browser:
        assert (await browser.get("/mcp")).status_code == 401
        protected = await browser.get("/.well-known/oauth-protected-resource/mcp")
        assert protected.json()["resource"] == RESOURCE
        discovery = await browser.get("/.well-known/oauth-authorization-server")
        assert discovery.json()["token_endpoint_auth_methods_supported"] == ["none"]
        assert discovery.json()["registration_endpoint"] == ORIGIN + "/register"
        invalid = await register(browser, callback="https://elsewhere.example.test/callback")
        assert invalid.status_code == 400

        await admin_sign_in(browser)
        for headers in ({}, {"Origin": "null"}, {"Origin": "https://elsewhere.example.test"}):
            csrf = await browser.post(
                ADMIN + "/invite",
                headers=headers,
                data={"id": uuid4().hex, "grants": "alpha:writer"},
            )
            assert csrf.status_code == 403
        invitation = await invite(browser, "alpha:writer\nbeta:reader")
        client_id, verifier, handle = await pending(browser, "Codex")
        foreign = await browser.get(
            "/authorize",
            params=authorize_params(client_id, verifier)
            | {"resource": "https://elsewhere.example.test/mcp"},
        )
        assert parse_qs(urlsplit(foreign.headers["location"]).query)["error"] == ["invalid_target"]
        assert (await enroll(browser, handle, token_urlsafe(24))).status_code == 400
        code = callback_code(await enroll(browser, handle, invitation, name="Laptop <work>"))
        assert (await exchange(browser, client_id, token_urlsafe(32), code)).status_code == 400
        tokens = await exchange(browser, client_id, verifier, code)
        assert tokens.status_code == 200, tokens.text
        access, refresh_token = tokens.json()["access_token"], tokens.json()["refresh_token"]
        assert (await exchange(browser, client_id, verifier, code)).status_code == 400
        assert await valid_projects(browser, access) == ["alpha", "beta"]

        async with authorized_client(browser, access) as session:
            data = {
                "agent": "ignored",
                "title": "Test",
                "content": "Saved through the public MCP",
                "category": "note",
            }
            await call(session, "save_memory", project="alpha", **data)
            context = await call(session, "get_context", project="alpha")
            assert "Saved through the public MCP" in str(context)
            for project in ("beta", "gamma"):
                failure = await session.call_tool("save_memory", {"project": project, **data})
                assert failure.is_error

        other_id, other_verifier, other_handle = await pending(browser, "OpenCode")
        assert (await enroll(browser, other_handle, invitation)).status_code == 400
        other_invite = await invite(browser, "beta:writer")
        other_code = callback_code(
            await enroll(browser, other_handle, other_invite, name="Worker VM")
        )
        other_token = (await exchange(browser, other_id, other_verifier, other_code)).json()[
            "access_token"
        ]
        panel = (await browser.get(ADMIN)).text
        assert "Laptop &lt;work&gt;" in panel and "Worker VM" in panel
        assert "Codex" in panel and "OpenCode" in panel
        assert all(secret not in panel for secret in (invitation, access, refresh_token))
        installation = re.search(
            r"Laptop &lt;work&gt;.*?name=\"id\" value=\"([a-f0-9]{32})\"", panel, re.DOTALL
        )
        assert installation is not None
        result = await browser.post(
            ADMIN + "/revoke", headers=BROWSER, data={"id": installation[1]}
        )
        assert result.status_code == 303
        assert (
            await browser.get("/mcp", headers={"Authorization": f"Bearer {access}"})
        ).status_code == 401
        assert (await refresh(browser, client_id, refresh_token)).status_code == 400
        assert await valid_projects(browser, other_token) == ["beta"]


async def test_invite_race_and_refresh_replay(browser) -> None:
    async with browser as browser:
        await admin_sign_in(browser)
        invitation = await invite(browser, "alpha:writer")
        flows = [await pending(browser), await pending(browser)]
        responses = await asyncio.gather(
            *(enroll(browser, handle, invitation) for _, _, handle in flows)
        )
        assert sorted(response.status_code for response in responses) == [303, 400]
        winning = next(
            index for index, response in enumerate(responses) if response.status_code == 303
        )
        client_id, verifier, _ = flows[winning]
        response = await exchange(browser, client_id, verifier, callback_code(responses[winning]))
        assert response.status_code == 200, response.text
        first_refresh = response.json()["refresh_token"]
        rotated = await refresh(browser, client_id, first_refresh)
        assert rotated.status_code == 200, rotated.text
        rotated_token = rotated.json()["access_token"]
        assert await valid_projects(browser, rotated_token) == ["alpha"]
        assert (await refresh(browser, client_id, first_refresh)).status_code == 400
        denied = await browser.get("/mcp", headers={"Authorization": f"Bearer {rotated_token}"})
        assert denied.status_code == 401
        assert (
            await refresh(browser, client_id, rotated.json()["refresh_token"])
        ).status_code == 400


async def test_expired_and_revoked_invitations_denied(browser, postgres) -> None:
    async with browser as http:
        await admin_sign_in(http)
        expired = await invite(http, "alpha:reader")
        with postgres.connection(write=True) as database:
            database.execute("UPDATE device_invites SET expires_at = now() - interval '1 second'")
        _, _, handle = await pending(http)
        assert (await enroll(http, handle, expired)).status_code == 400

        revoked = await invite(http, "alpha:reader")
        with postgres.connection() as database:
            row = database.execute(
                "SELECT id FROM device_invites WHERE expires_at > now()"
            ).fetchone()
        assert row is not None
        result = await http.post(ADMIN + "/revoke-invite", headers=BROWSER, data={"id": row["id"]})
        assert result.status_code == 303
        assert (await enroll(http, handle, revoked)).status_code == 400


async def test_invitation_scope_applies_roles_to_current_and_future_projects(browser, postgres):
    data = {
        "agent": "fixture",
        "title": "A memory",
        "content": "Present before the agent enrolled",
        "category": "note",
    }
    memory = MemoryService(postgres).save_memory(SaveMemory(project="existing", **data))
    async with browser as http:
        await admin_sign_in(http)
        panel = (await http.get(ADMIN)).text
        assert 'name="scope" value="specific" checked' in panel
        assert 'name="scope" value="all"' in panel
        assert 'name="project:existing"' in panel

        invalid = await http.post(
            ADMIN + "/invite", headers=BROWSER, data={"id": uuid4().hex, "scope": "all"}
        )
        assert invalid.status_code == 400
        assert 'name="scope" value="all" checked' in invalid.text

        invitations = {
            "selected": await invite(
                http, scope="specific", role="writer", **{"project:existing": "on"}
            ),
            "reader": await invite(http, scope="all", role="reader"),
            "writer": await invite(http, scope="all", role="writer"),
        }
        assert (
            'All projects (current and future)<span class="grant-role">writer</span>'
            in (await http.get(ADMIN)).text
        )
        tokens = {}
        for name, invitation in invitations.items():
            client_id, verifier, handle = await pending(http)
            code = callback_code(await enroll(http, handle, invitation, name=name))
            issued = await exchange(http, client_id, verifier, code)
            assert issued.status_code == 200
            tokens[name] = issued.json()

        assert await valid_projects(http, tokens["writer"]["access_token"]) == ["existing"]
        async with authorized_client(http, tokens["writer"]["access_token"]) as session:
            written = await call(session, "save_memory", project="future", **data)
            assert written["project"] == "future"
            failure = await session.call_tool(
                "delete_memory", {"project": "existing", "memory_id": memory.id, "confirm": True}
            )
            assert failure.is_error
            first = await call(session, "list_projects", limit=1)
            second = await call(session, "list_projects", cursor=first["next_cursor"], limit=1)
            assert [page["projects"][0]["slug"] for page in (first, second)] == [
                "existing",
                "future",
            ]

        assert await valid_projects(http, tokens["selected"]["access_token"]) == ["existing"]
        async with authorized_client(http, tokens["selected"]["access_token"]) as session:
            await call(session, "save_memory", project="existing", **data)
            assert (await session.call_tool("get_context", {"project": "future"})).is_error
        async with authorized_client(http, tokens["reader"]["access_token"]) as session:
            for project in ("existing", "future"):
                context = await call(session, "get_context", project=project)
                assert "Present before the agent enrolled" in str(context)
            for project in ("future", "yet-uncreated"):
                assert (
                    await session.call_tool("save_memory", {"project": project, **data})
                ).is_error

        panel = (await http.get(ADMIN)).text
        writer = re.search(
            r'<h3>writer</h3>.*?All projects \(current and future\)<span class="grant-role">writer'
            r".*?name=\"id\" value=\"([a-f0-9]{32})\"",
            panel,
            re.DOTALL,
        )
        assert writer is not None
        revoked = await http.post(ADMIN + "/revoke", headers=BROWSER, data={"id": writer[1]})
        assert revoked.status_code == 303
        assert (
            await http.get(
                "/mcp", headers={"Authorization": f"Bearer {tokens['writer']['access_token']}"}
            )
        ).status_code == 401
        assert await valid_projects(http, tokens["reader"]["access_token"]) == [
            "existing",
            "future",
        ]


def test_project_scope_upgrade_preserves_legacy_installations_and_invites(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = PostgresDatabase(postgres_dsn)
    identity = Identity(ORIGIN + "/", "legacy-device")
    another = Identity(ORIGIN + "/", "another-device")
    with monkeypatch.context() as old:
        old.setattr(postgres_module, "POSTGRES_MIGRATIONS", postgres_module.POSTGRES_MIGRATIONS[:4])
        database.initialize()
        with database.connection(write=True) as db:
            db.execute("INSERT INTO device_clients (id, metadata) VALUES ('legacy', '{}')")
            db.execute(
                """INSERT INTO device_installations (id, client_id, issuer, name, principal)
                   VALUES (?, 'legacy', ?, 'Old laptop', ?)""",
                (identity.subject, identity.issuer, identity.agent),
            )
            db.execute(
                """INSERT INTO device_invites (id, digest, issuer, grants, expires_at)
                   VALUES ('old-invitation', ?, ?, '{"other":"reader"}',
                           now() + interval '5 minutes')""",
                (secret_digest("legacy-code"), identity.issuer),
            )
            grant_project(db, "existing", identity, "writer", actor="test")
            grant_project(db, "other", another, "reader", actor="test")

    database.initialize()
    store = DeviceStore(database, identity.issuer)
    assert store.installations()[0]["all_projects_role"] is None
    pending = store.invites()[0]
    assert pending["all_projects_role"] is None and pending["grants"] == {"other": "reader"}
    access = AccessService(database, allow_all_projects=True)
    assert [p.slug for p in access.list_projects(identity, ListProjectsInput()).projects] == [
        "existing"
    ]
