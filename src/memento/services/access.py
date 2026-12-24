from memento.access_models import (
    DeleteInput,
    DeleteResult,
    ExportInput,
    ExportPage,
    ProjectMetrics,
    ProjectRole,
    PurgeInput,
    PurgeResult,
    RetentionInput,
    RetentionResult,
)
from memento.database import Connection
from memento.identity import AccessDenied, Identity
from memento.models import (
    Checkpoint,
    ListProjectsInput,
    Memory,
    Project,
    ProjectInput,
    ProjectPage,
)
from memento.postgres import PostgresDatabase
from memento.repositories.projects import ensure_project, timestamp
from memento.services.memory import _checkpoint, _memory

ROLE_RANK = {"reader": 1, "writer": 2, "admin": 3}
EXPORT_QUERIES = {
    "memories": """SELECT m.* FROM memories m JOIN projects p ON p.id = m.project_id
                   WHERE p.slug = ? AND m.id > ? ORDER BY m.id LIMIT ?""",
    "checkpoints": """SELECT c.* FROM checkpoints c JOIN projects p ON p.id = c.project_id
                      WHERE p.slug = ? AND c.id > ? ORDER BY c.id LIMIT ?""",
}


def _audit(
    connection: Connection,
    actor: str,
    operation: str,
    decision: str,
    project_id: int | None,
    *,
    target: str | None = None,
) -> None:
    connection.execute(
        "INSERT INTO access_audit (actor, operation, decision, project_id, target) "
        "VALUES (?, ?, ?, ?, ?)",
        (actor, operation, decision, project_id, target),
    )


def grant_project(
    connection: Connection, project: str, identity: Identity, role: ProjectRole, *, actor: str
) -> None:
    project_id = ensure_project(connection, project, timestamp())
    connection.execute(
        """INSERT INTO project_permissions VALUES (?, ?, ?)
           ON CONFLICT (project_id, principal) DO UPDATE SET role = excluded.role""",
        (project_id, identity.agent, role),
    )
    _audit(connection, actor, f"grant_{role}", "changed", project_id, target=identity.agent)


class AccessService:
    def __init__(self, database: PostgresDatabase, *, allow_all_projects: bool = False) -> None:
        self.database = database
        self.allow_all_projects = allow_all_projects

    def _all_projects_role(self, connection: Connection, identity: Identity) -> ProjectRole | None:
        if not self.allow_all_projects:
            return None
        device = connection.execute(
            """SELECT all_projects_role FROM device_installations
               WHERE principal = ? AND revoked_at IS NULL""",
            (identity.agent,),
        ).fetchone()
        return device["all_projects_role"] if device else None

    def require(
        self,
        identity: Identity,
        project: str,
        operation: str,
        required: ProjectRole,
        *,
        creates_project: bool = False,
    ) -> ProjectRole:
        with self.database.connection(write=True) as connection:
            row = connection.execute(
                """SELECT p.id, acl.role FROM projects p
                   LEFT JOIN project_permissions acl ON p.id = acl.project_id AND acl.principal = ?
                   WHERE p.slug = ?""",
                (identity.agent, project),
            ).fetchone()
            all_projects_role = self._all_projects_role(connection, identity)
            role = all_projects_role or (row["role"] if row is not None else None)
            allowed = (
                row is not None or (creates_project and all_projects_role is not None)
            ) and ROLE_RANK.get(role, 0) >= ROLE_RANK[required]
            _audit(
                connection,
                identity.agent,
                operation,
                "allowed" if allowed else "denied",
                row["id"] if row else None,
            )
        if not allowed or role is None:
            raise AccessDenied("Access denied for this project and operation.")
        return role

    def list_projects(self, identity: Identity, request: ListProjectsInput) -> ProjectPage:
        with self.database.connection(write=True) as connection:
            all_projects = self._all_projects_role(connection, identity) is not None
            rows = connection.execute(
                """SELECT p.* FROM projects p
                   LEFT JOIN project_permissions acl ON acl.project_id = p.id AND acl.principal = ?
                   WHERE (? OR acl.principal IS NOT NULL) AND p.id > ?
                   ORDER BY p.id LIMIT ?""",
                (identity.agent, all_projects, request.cursor or 0, request.limit + 1),
            ).fetchall()
            _audit(connection, identity.agent, "list_projects", "allowed", None)
        projects = [Project(**dict(row)) for row in rows[: request.limit]]
        return ProjectPage(
            projects=projects,
            next_cursor=projects[-1].id if len(rows) > request.limit else None,
        )

    def grant(self, project: str, identity: Identity, role: ProjectRole) -> None:
        with self.database.connection(write=True) as connection:
            grant_project(connection, project, identity, role, actor="local-admin")

    def revoke(self, project: str, identity: Identity) -> bool:
        with self.database.connection(write=True) as connection:
            row = connection.execute(
                """DELETE FROM project_permissions acl USING projects p
                   WHERE p.slug = ? AND p.id = acl.project_id AND acl.principal = ?
                   RETURNING acl.project_id""",
                (project, identity.agent),
            ).fetchone()
            if row is not None:
                _audit(
                    connection,
                    "local-admin",
                    "revoke",
                    "changed",
                    row["project_id"],
                    target=identity.agent,
                )
        return row is not None

    def export(self, request: ExportInput) -> ExportPage:
        with self.database.connection() as connection:
            rows = connection.execute(
                EXPORT_QUERIES[request.resource],
                (request.project, request.cursor or 0, request.limit + 1),
            ).fetchall()
        records: list[Memory | Checkpoint] = []
        for row in rows[: request.limit]:
            if request.resource == "memories":
                records.append(_memory(row, request.project))
            else:
                checkpoint = _checkpoint(row, request.project)
                assert checkpoint is not None
                records.append(checkpoint)
        return ExportPage(
            records=records,
            next_cursor=rows[request.limit - 1]["id"] if len(rows) > request.limit else None,
        )

    def delete_memory(self, request: DeleteInput) -> DeleteResult:
        with self.database.connection(write=True) as connection:
            row = connection.execute(
                """DELETE FROM memories m USING projects p
                   WHERE p.slug = ? AND m.project_id = p.id AND m.id = ? RETURNING m.id""",
                (request.project, request.memory_id),
            ).fetchone()
        return DeleteResult(deleted=row is not None)

    def set_retention(self, request: RetentionInput) -> RetentionResult:
        with self.database.connection(write=True) as connection:
            if request.days is None:
                connection.execute(
                    """DELETE FROM memory_retention r USING projects p
                       WHERE r.project_id = p.id AND p.slug = ?""",
                    (request.project,),
                )
            else:
                connection.execute(
                    """INSERT INTO memory_retention (project_id, days)
                       SELECT id, ? FROM projects WHERE slug = ?
                       ON CONFLICT (project_id) DO UPDATE SET days = excluded.days""",
                    (request.days, request.project),
                )
        return RetentionResult(days=request.days)

    def purge(self, request: PurgeInput) -> PurgeResult:
        with self.database.connection(write=not request.dry_run) as connection:
            candidates = connection.execute(
                """SELECT m.id FROM memories m
                   JOIN memory_retention r ON r.project_id = m.project_id
                   JOIN projects p ON p.id = m.project_id
                   WHERE p.slug = ?
                     AND m.created_at::timestamptz <
                         statement_timestamp() - make_interval(days => r.days)
                   ORDER BY m.id LIMIT ?""",
                (request.project, request.limit + 1),
            ).fetchall()
            ids = [row["id"] for row in candidates[: request.limit]]
            deleted = 0
            if ids and not request.dry_run:
                rows = connection.execute(
                    """DELETE FROM memories m USING projects p, memory_retention r
                       WHERE p.slug = ? AND p.id = m.project_id AND p.id = r.project_id
                         AND m.id = ANY(?)
                         AND m.created_at::timestamptz <
                             statement_timestamp() - make_interval(days => r.days)
                       RETURNING m.id""",
                    (request.project, ids),
                ).fetchall()
                deleted = len(rows)
        return PurgeResult(
            eligible=len(ids), deleted=deleted, has_more=len(candidates) > request.limit
        )

    def metrics(self, request: ProjectInput) -> ProjectMetrics:
        with self.database.connection() as connection:
            row = connection.execute(
                """SELECT
                      (SELECT count(*) FROM memories WHERE project_id = p.id) AS memories,
                      (SELECT count(*) FROM checkpoints WHERE project_id = p.id) AS checkpoints,
                      (SELECT count(*) FROM tasks WHERE project_id = p.id) AS tasks,
                      (SELECT count(*) FROM agents WHERE project_id = p.id) AS agents,
                      (SELECT count(*) FROM access_audit WHERE project_id = p.id
                         AND decision = 'allowed') AS allowed_requests,
                      (SELECT count(*) FROM access_audit WHERE project_id = p.id
                         AND decision = 'denied') AS denied_requests
                   FROM projects p WHERE p.slug = ?""",
                (request.project,),
            ).fetchone()
        assert row is not None
        return ProjectMetrics(**dict(row))
