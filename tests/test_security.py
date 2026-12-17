import json
import socket
import ssl
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import time
from typing import Any

import httpx2
import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from memento.config import ConfigurationError, Settings
from memento.identity import OAUTH_SCOPE, Identity, LocalJwksVerifier
from memento.postgres import PostgresDatabase
from memento.services.access import AccessService
from scripts.smoke_test import call, local_server

ISSUER = "https://issuer.example/realms/test"


def signing_jwk(key: rsa.RSAPrivateKey, kid: str = "test") -> dict[str, Any]:
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return dict(jwk, alg="RS256", kid=kid, use="sig")


def signed(key: rsa.RSAPrivateKey, resource: str, subject: str, **overrides: Any) -> str:
    now = int(time())
    claims = dict(
        iss=ISSUER,
        aud=resource,
        sub=subject,
        scope=OAUTH_SCOPE,
        client_id="test-client",
        iat=now,
        exp=now + 300,
    )
    return jwt.encode(
        claims | overrides,
        key,
        algorithm="RS256",
        headers={
            "kid": "test",
            "typ": "at+JWT",
        },
    )


def prepare_security(
    tmp_path: Path, port: int
) -> tuple[dict[str, str], rsa.RSAPrivateKey, ssl.SSLContext]:
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    tls_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwks = tmp_path / "jwks.json"
    jwks.write_text(json.dumps({"keys": [signing_jwk(signing_key)]}))
    keyfile = tmp_path / "tls.key"
    keyfile.write_bytes(
        tls_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    certificate = tmp_path / "tls.pem"
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test localhost")])
    now = datetime.now(UTC)
    import ipaddress

    certificate.write_bytes(
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(tls_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(tls_key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
    )
    return (
        {
            "MEMENTO_OAUTH_ISSUER": ISSUER,
            "MEMENTO_OAUTH_RESOURCE": f"https://127.0.0.1:{port}/mcp",
            "MEMENTO_OAUTH_JWKS": str(jwks),
            "MEMENTO_TLS_CERT": str(certificate),
            "MEMENTO_TLS_KEY": str(keyfile),
        },
        signing_key,
        ssl.create_default_context(cafile=str(certificate)),
    )


@contextmanager
def protected_server(
    tmp_path: Path, dsn: str, **settings: str
) -> Iterator[tuple[str, rsa.RSAPrivateKey, ssl.SSLContext]]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env, key, tls = prepare_security(tmp_path, port)
    with local_server(
        tmp_path / "unused.sqlite",
        port=port,
        log_file=tmp_path / "server.log",
        environment=env | settings | {"MEMENTO_POSTGRES_DSN": dsn},
    ) as url:
        yield url, key, tls


@asynccontextmanager
async def signed_session(url: str, tls: ssl.SSLContext, token: str) -> AsyncIterator[ClientSession]:
    async with httpx2.AsyncClient(verify=tls, headers={"Authorization": f"Bearer {token}"}) as http:
        async with streamable_http_client(url, http_client=http) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=5) as session:
                await session.initialize()
                yield session


@pytest.mark.parametrize(
    "env",
    [
        {"MEMENTO_OAUTH_ISSUER": ISSUER},
        {"MEMENTO_TLS_KEY": "missing.key"},
    ],
)
def test_incomplete_security_configuration_fails_closed(env: dict[str, str]) -> None:
    with pytest.raises(ConfigurationError, match="OAuth mode requires"):
        Settings.from_env(env)


async def test_jwt_audience_issuer_expiration_and_rotation(tmp_path: Path) -> None:
    env, original_key, _ = prepare_security(tmp_path, 8000)
    settings = Settings.from_env(env | {"MEMENTO_POSTGRES_DSN": "host=localhost"})
    assert settings.security is not None
    verifier = LocalJwksVerifier(settings.security)
    friendly = signed(original_key, settings.security.resource, "reader")
    assert await verifier.verify_token(friendly)
    old_scope = await verifier.verify_token(
        signed(original_key, settings.security.resource, "reader", scope="agent-memory")
    )
    assert old_scope is not None and OAUTH_SCOPE in old_scope.scopes
    for invalid in (
        signed(original_key, "https://wrong.example/mcp", "reader"),
        signed(original_key, settings.security.resource, "reader", iss="https://wrong.example"),
        signed(original_key, settings.security.resource, "reader", exp=int(time()) - 1),
        signed(original_key, settings.security.resource, "reader", exp=int(time()) + 5000),
        jwt.encode({"sub": "reader"}, "symmetric-test-key-32-bytes-only-123", algorithm="HS256"),
    ):
        assert await verifier.verify_token(invalid) is None

    replacement = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    next_file = tmp_path / "new-jwks.json"
    next_file.write_text(json.dumps({"keys": [signing_jwk(replacement)]}))
    next_file.replace(settings.security.jwks_path)
    assert await verifier.verify_token(friendly) is None
    assert await verifier.verify_token(signed(replacement, settings.security.resource, "reader"))


async def test_oauth_tls_acl_attribution_and_revocation(
    postgres: PostgresDatabase, postgres_dsn: str, tmp_path: Path
) -> None:
    access = AccessService(postgres)
    writer = Identity(ISSUER, "writer")
    reader = Identity(ISSUER, "reader")
    access.grant("alpha", writer, "writer")
    access.grant("alpha", reader, "reader")
    access.grant("other", writer, "reader")

    with protected_server(tmp_path, postgres_dsn) as (url, key, tls):
        async with httpx2.AsyncClient(verify=tls) as http:
            response = await http.get(url)
            assert response.status_code == 401
            assert "resource_metadata" in response.headers["www-authenticate"]
            metadata = await http.get(
                url.replace("/mcp", "/.well-known/oauth-protected-resource/mcp")
            )
            assert metadata.status_code == 200
            assert metadata.json()["resource"] == url
            assert metadata.json()["authorization_servers"] == [ISSUER]
            assert (await http.get(url, headers={"Host": "invalid.example"})).status_code == 421
            assert (
                await http.get(url, headers={"Origin": "https://invalid.example"})
            ).status_code == 403
            token_without_scope = signed(key, url, "reader", scope="different")
            unauth = await http.get(url, headers={"Authorization": f"Bearer {token_without_scope}"})
            assert unauth.status_code == 403

        async with signed_session(url, tls, signed(key, url, "writer")) as session:
            identity = await call(session, "get_identity")
            assert identity["agent"] == writer.agent
            saved = await call(
                session,
                "save_memory",
                project="alpha",
                agent="forged-agent",
                category="note",
                title="Test",
                content="fake-secret-marker",
            )
            assert saved["agent"] == writer.agent
            await call(session, "register_agent", project="alpha", request_id="register")
            invalid_project = await session.call_tool(
                "save_memory", dict(project="unknown", category="note", title="x", content="x")
            )
            assert invalid_project.is_error
            access.revoke("alpha", writer)
            revoked = await session.call_tool("get_context", {"project": "alpha"})
            assert revoked.is_error

        async with signed_session(url, tls, signed(key, url, "reader")) as session:
            page = await call(session, "list_projects")
            assert [project["slug"] for project in page["projects"]] == ["alpha"]
            assert (await call(session, "get_context", project="alpha"))["memories"] == [saved]
            denied = await session.call_tool(
                "create_task",
                dict(project="alpha", title="test", description="test", request_id="task"),
            )
            assert denied.is_error
            assert (await session.call_tool("get_context", {"project": "other"})).is_error
            export = await session.call_tool(
                "export_project", {"project": "alpha", "resource": "memories"}
            )
            assert export.is_error
    with postgres.connection() as connection:
        decisions = connection.execute(
            "SELECT actor, operation, decision, target FROM access_audit ORDER BY id"
        ).fetchall()
        assert any(
            row["target"] == writer.agent and row["operation"] == "revoke" for row in decisions
        )
        assert any(
            row["decision"] == "denied" and row["actor"] == reader.agent for row in decisions
        )
        assert "fake-secret-marker" not in repr(decisions) and "forged-agent" not in repr(decisions)
    assert "fake-secret-marker" not in (tmp_path / "server.log").read_text()


async def test_admin_export_retention_delete_and_metrics(
    postgres: PostgresDatabase, postgres_dsn: str, tmp_path: Path
) -> None:
    access = AccessService(postgres)
    access.grant("records", Identity(ISSUER, "admin"), "admin")
    with protected_server(tmp_path, postgres_dsn) as (url, key, tls):
        async with signed_session(url, tls, signed(key, url, "admin")) as session:
            older = await call(
                session,
                "save_memory",
                project="records",
                category="note",
                title="Old",
                content="old",
            )
            newer = await call(
                session,
                "save_memory",
                project="records",
                category="note",
                title="New",
                content="new",
            )
            await call(
                session,
                "save_checkpoint",
                project="records",
                summary="Test checkpoint",
                completed=[],
                pending=[],
                blockers=[],
                modified_files=[],
                next_steps=[],
                dirty_worktree=False,
            )
            first = await call(
                session, "export_project", project="records", resource="memories", limit=1
            )
            assert first["records"] == [older] and first["next_cursor"] == older["id"]
            second = await call(
                session,
                "export_project",
                project="records",
                resource="memories",
                cursor=first["next_cursor"],
            )
            assert second["records"] == [newer]
            cps = await call(session, "export_project", project="records", resource="checkpoints")
            assert cps["records"][0]["summary"] == "Test checkpoint"
            assert await call(session, "set_memory_retention", project="records", days=7) == {
                "days": 7
            }
            with postgres.connection(write=True) as connection:
                connection.execute(
                    "UPDATE memories SET created_at = '2020-01-01T00:00:00+00:00' WHERE id = ?",
                    (older["id"],),
                )
            preview = await call(session, "purge_expired_memories", project="records")
            assert preview == {"eligible": 1, "deleted": 0, "has_more": False}
            purge = await call(session, "purge_expired_memories", project="records", dry_run=False)
            assert purge == preview | {"deleted": 1}
            deleted = await call(
                session,
                "delete_memory",
                project="records",
                memory_id=newer["id"],
                confirm=True,
            )
            assert deleted == {"deleted": True}
            metrics = await call(session, "get_project_metrics", project="records")
            assert metrics["memories"] == 0 and metrics["checkpoints"] == 1
            assert metrics["allowed_requests"] >= 10


async def test_limit_https_requests_and_bodies(postgres_dsn: str, tmp_path: Path) -> None:
    with protected_server(tmp_path, postgres_dsn, MEMENTO_REQUESTS_PER_MINUTE="1") as (
        url,
        _,
        tls,
    ):
        async with httpx2.AsyncClient(verify=tls) as http:
            oversized = await http.post(url, content=b" " * (128 * 1024 + 1))
            assert oversized.status_code == 413
            limited = await http.get(url)
            assert limited.status_code == 429
            assert limited.headers["retry-after"] == "60"
