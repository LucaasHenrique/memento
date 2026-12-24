import json
from hashlib import sha256
from secrets import token_urlsafe
from typing import Any
from uuid import uuid4

from memento.access_models import ProjectRole
from memento.identity import Identity
from memento.postgres import PostgresConnection, PostgresDatabase
from memento.services.access import _audit, grant_project

INVITE_SECONDS = 15 * 60
LOGIN_SECONDS = 10 * 60
CODE_SECONDS = 5 * 60
ACCESS_SECONDS = 15 * 60
REFRESH_SECONDS = 30 * 24 * 60 * 60
ADMIN_SECONDS = 8 * 60 * 60

CREDENTIAL_LOOKUP = """
    SELECT c.*, i.client_id FROM device_credentials c
    JOIN device_installations i ON i.id = c.installation_id
    WHERE c.digest = ? AND c.kind = ? AND i.issuer = ? AND i.revoked_at IS NULL
      AND c.expires_at > now()
"""


def secret_digest(secret: str) -> str:
    return sha256(secret.encode()).hexdigest()


class DeviceStore:
    def __init__(self, database: PostgresDatabase, issuer: str) -> None:
        self.database = database
        self.issuer = issuer

    def get_client(self, client_id: str) -> dict[str, Any] | None:
        with self.database.connection() as db:
            row = db.execute(
                """SELECT metadata FROM device_clients
                   WHERE id = ? AND (created_at > now() - interval '1 day'
                   OR EXISTS (SELECT 1 FROM device_installations WHERE client_id = ?))""",
                (client_id, client_id),
            ).fetchone()
        return row["metadata"] if row else None

    def register_client(self, client_id: str, metadata: dict[str, Any]) -> bool:
        with self.database.connection(write=True) as db:
            db.execute("SELECT pg_advisory_xact_lock(483926582)")
            db.execute(
                """DELETE FROM device_clients c WHERE c.created_at <= now() - interval '1 day'
                   AND NOT EXISTS (SELECT 1 FROM device_installations i WHERE i.client_id = c.id)"""
            )
            row = db.execute(
                """INSERT INTO device_clients (id, metadata)
                   SELECT ?, ?::jsonb
                   WHERE (SELECT count(*) FROM device_clients c WHERE NOT EXISTS (
                       SELECT 1 FROM device_installations i WHERE i.client_id = c.id
                   )) < 4096
                   RETURNING id""",
                (client_id, json.dumps(metadata)),
            ).fetchone()
        return row is not None

    def create_login(self, client_id: str, params: dict[str, Any]) -> str | None:
        handle = token_urlsafe(32)
        with self.database.connection(write=True) as db:
            db.execute("DELETE FROM device_login_requests WHERE expires_at <= now()")
            row = db.execute(
                """INSERT INTO device_login_requests (digest, client_id, issuer, params, expires_at)
                   SELECT ?, ?, ?, ?::jsonb, now() + ? * interval '1 second'
                   FROM device_clients WHERE id = ? FOR UPDATE
                   RETURNING digest""",
                (
                    secret_digest(handle),
                    client_id,
                    self.issuer,
                    json.dumps(params),
                    LOGIN_SECONDS,
                    client_id,
                ),
            ).fetchone()
        return handle if row else None

    def agent_name(self, handle: str) -> str | None:
        with self.database.connection() as db:
            row = db.execute(
                """SELECT c.metadata->>'client_name' AS name FROM device_login_requests r
                   JOIN device_clients c ON c.id = r.client_id
                   WHERE r.digest = ? AND r.issuer = ? AND r.expires_at > now()""",
                (secret_digest(handle), self.issuer),
            ).fetchone()
        return (row["name"] or "MCP client") if row else None

    def create_invite(
        self,
        invite_id: str,
        grants: dict[str, ProjectRole],
        *,
        all_projects_role: ProjectRole | None = None,
    ) -> str | None:
        invite = token_urlsafe(24)
        with self.database.connection(write=True) as db:
            db.execute("DELETE FROM device_invites WHERE expires_at <= now()")
            result = db.execute(
                """INSERT INTO device_invites
                   (id, digest, issuer, grants, all_projects_role, expires_at)
                   VALUES (?, ?, ?, ?::jsonb, ?, now() + ? * interval '1 second')
                   ON CONFLICT (id) DO NOTHING RETURNING id""",
                (
                    invite_id,
                    secret_digest(invite),
                    self.issuer,
                    json.dumps(grants),
                    all_projects_role,
                    INVITE_SECONDS,
                ),
            ).fetchone()
        return invite if result else None

    def project_slugs(self) -> list[str]:
        with self.database.connection() as db:
            projects = db.execute("SELECT slug FROM projects ORDER BY slug").fetchall()
        return [row["slug"] for row in projects]

    def invites(self) -> list[Any]:
        with self.database.connection() as db:
            return db.execute(
                """SELECT id, grants, all_projects_role, expires_at FROM device_invites
                   WHERE issuer = ? AND used_at IS NULL AND expires_at > now()
                   ORDER BY expires_at""",
                (self.issuer,),
            ).fetchall()

    def revoke_invite(self, invite_id: str) -> None:
        with self.database.connection(write=True) as db:
            db.execute(
                """UPDATE device_invites SET used_at = now()
                   WHERE id = ? AND issuer = ? AND used_at IS NULL""",
                (invite_id, self.issuer),
            )

    def enroll(self, handle: str, invite: str, name: str) -> tuple[str, dict[str, Any]] | None:
        handle_digest = secret_digest(handle)
        with self.database.connection(write=True) as db:
            login = db.execute(
                """SELECT client_id, params FROM device_login_requests
                   WHERE digest = ? AND issuer = ? AND expires_at > now() FOR UPDATE""",
                (handle_digest, self.issuer),
            ).fetchone()
            if login is None:
                return None
            grant = db.execute(
                """UPDATE device_invites SET used_at = now() WHERE digest = ? AND issuer = ?
                   AND used_at IS NULL AND expires_at > now()
                   RETURNING grants, all_projects_role""",
                (secret_digest(invite), self.issuer),
            ).fetchone()
            if grant is None:
                return None
            db.execute("DELETE FROM device_login_requests WHERE digest = ?", (handle_digest,))
            installation = uuid4().hex
            identity = Identity(self.issuer, installation)
            db.execute(
                """INSERT INTO device_installations
                   (id, client_id, issuer, name, principal, all_projects_role)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    installation,
                    login["client_id"],
                    self.issuer,
                    name,
                    identity.agent,
                    grant["all_projects_role"],
                ),
            )
            if grant["all_projects_role"] is not None:
                _audit(
                    db,
                    "public-admin",
                    f"grant_all_projects_{grant['all_projects_role']}",
                    "changed",
                    None,
                    target=identity.agent,
                )
            for project, role in sorted(grant["grants"].items()):
                grant_project(db, project, identity, role, actor="public-admin")
            code = self._issue(db, installation, "code", CODE_SECONDS, login["params"])
        return code, login["params"]

    def _issue(
        self,
        db: PostgresConnection,
        installation: str,
        kind: str,
        seconds: int,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        token = token_urlsafe(32)
        db.execute(
            """INSERT INTO device_credentials
               (digest, installation_id, kind, expires_at, metadata)
               VALUES (?, ?, ?, now() + ? * interval '1 second', ?::jsonb)""",
            (secret_digest(token), installation, kind, seconds, json.dumps(metadata or {})),
        )
        return token

    def credential(self, token: str, kind: str) -> Any:
        with self.database.connection() as db:
            return db.execute(
                CREDENTIAL_LOOKUP, (secret_digest(token), kind, self.issuer)
            ).fetchone()

    def exchange(self, token: str, kind: str, client_id: str) -> tuple[str, str] | None:
        digest = secret_digest(token)
        with self.database.connection(write=True) as db:
            row = db.execute(
                CREDENTIAL_LOOKUP + " AND i.client_id = ? FOR UPDATE OF i, c",
                (digest, kind, self.issuer, client_id),
            ).fetchone()
            if row is None:
                return None
            installation = row["installation_id"]
            if row["used_at"] is not None:
                if kind == "refresh":
                    self._revoke(db, installation, "refresh-replay")
                return None
            db.execute("UPDATE device_credentials SET used_at = now() WHERE digest = ?", (digest,))
            db.execute("DELETE FROM device_credentials WHERE expires_at <= now()")
            access = self._issue(db, installation, "access", ACCESS_SECONDS)
            refresh = self._issue(db, installation, "refresh", REFRESH_SECONDS)
        return access, refresh

    def installations(self) -> list[Any]:
        with self.database.connection() as db:
            return db.execute(
                """SELECT i.id, i.name, i.created_at, i.revoked_at, i.all_projects_role,
                          c.metadata->>'client_name' AS agent,
                          COALESCE((SELECT jsonb_object_agg(p.slug, a.role)
                            FROM project_permissions a JOIN projects p ON p.id = a.project_id
                            WHERE a.principal = i.principal), '{}') AS grants
                   FROM device_installations i JOIN device_clients c ON c.id = i.client_id
                   WHERE i.issuer = ? ORDER BY i.created_at DESC, i.id""",
                (self.issuer,),
            ).fetchall()

    def _revoke(self, db: PostgresConnection, installation: str, actor: str) -> None:
        row = db.execute(
            """UPDATE device_installations SET revoked_at = now()
               WHERE id = ? AND issuer = ? AND revoked_at IS NULL RETURNING principal""",
            (installation, self.issuer),
        ).fetchone()
        if row is not None:
            _audit(db, actor, "revoke_installation", "changed", None, target=row["principal"])

    def revoke_installation(self, installation: str, *, actor: str = "public-admin") -> None:
        with self.database.connection(write=True) as db:
            self._revoke(db, installation, actor)

    def create_admin_session(self, digest: str) -> None:
        with self.database.connection(write=True) as db:
            db.execute("DELETE FROM device_admin_sessions WHERE expires_at <= now()")
            db.execute(
                """INSERT INTO device_admin_sessions VALUES
                   (?, ?, now() + ? * interval '1 second')""",
                (digest, self.issuer, ADMIN_SECONDS),
            )

    def admin_session_valid(self, digest: str) -> bool:
        with self.database.connection() as db:
            return (
                db.execute(
                    """SELECT 1 FROM device_admin_sessions
                   WHERE digest = ? AND issuer = ? AND expires_at > now()""",
                    (digest, self.issuer),
                ).fetchone()
                is not None
            )

    def remove_admin_session(self, digest: str) -> None:
        with self.database.connection(write=True) as db:
            db.execute(
                "DELETE FROM device_admin_sessions WHERE digest = ? AND issuer = ?",
                (digest, self.issuer),
            )
