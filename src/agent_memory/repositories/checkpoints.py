import json

from agent_memory.database import Connection, Database, Row
from agent_memory.repositories.projects import ensure_project, timestamp, verify_retry

ARRAY_FIELDS = ("completed", "pending", "blockers", "modified_files", "next_steps")


class CheckpointRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def save(
        self,
        project: str,
        *,
        agent: str,
        summary: str,
        completed: list[str],
        pending: list[str],
        blockers: list[str],
        branch: str | None,
        commit_hash: str | None,
        modified_files: list[str],
        next_steps: list[str],
        dirty_worktree: bool,
        request_id: str | None,
    ) -> Row:
        payload = {
            "agent": agent,
            "summary": summary,
            "completed": json.dumps(completed, ensure_ascii=False),
            "pending": json.dumps(pending, ensure_ascii=False),
            "blockers": json.dumps(blockers, ensure_ascii=False),
            "branch": branch,
            "commit_hash": commit_hash,
            "modified_files": json.dumps(modified_files, ensure_ascii=False),
            "next_steps": json.dumps(next_steps, ensure_ascii=False),
            "dirty_worktree": int(dirty_worktree),
        }
        created_at = timestamp()
        with self.database.connection(write=True) as connection:
            project_id = ensure_project(connection, project, created_at)
            row = connection.execute(
                """
                INSERT INTO checkpoints (
                    project_id, agent, summary, completed, pending, blockers, branch, commit_hash,
                    modified_files, next_steps, dirty_worktree, created_at, request_id
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT (project_id, request_id) DO NOTHING
                RETURNING *
                """,
                (project_id, *payload.values(), created_at, request_id),
            ).fetchone()
            if row is not None:
                return row
            original = connection.execute(
                "SELECT * FROM checkpoints WHERE project_id = ? AND request_id = ?",
                (project_id, request_id),
            ).fetchone()
            return verify_retry(original, payload)

    def latest(self, connection: Connection, project: str) -> Row | None:
        return connection.execute(
            """
            SELECT c.* FROM checkpoints AS c
            JOIN projects AS p ON p.id = c.project_id
            WHERE p.slug = ? ORDER BY c.id DESC LIMIT 1
            """,
            (project,),
        ).fetchone()
