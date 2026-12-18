from memento.database import Connection, Database, Row
from memento.repositories.projects import ensure_project, timestamp, verify_retry


class MemoryRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def save(
        self,
        project: str,
        *,
        agent: str,
        category: str,
        title: str,
        content: str,
        request_id: str | None,
    ) -> Row:
        payload = dict(agent=agent, category=category, title=title, content=content)
        created_at = timestamp()
        with self.database.connection(write=True) as connection:
            project_id = ensure_project(connection, project, created_at)
            row = connection.execute(
                """
                INSERT INTO memories (project_id, agent, category, title, content,
                                      created_at, request_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (project_id, request_id) DO NOTHING
                RETURNING *
                """,
                (project_id, agent, category, title, content, created_at, request_id),
            ).fetchone()
            if row is not None:
                return row
            original = connection.execute(
                "SELECT * FROM memories WHERE project_id = ? AND request_id = ?",
                (project_id, request_id),
            ).fetchone()
            return verify_retry(original, payload)

    def find(
        self,
        connection: Connection,
        project: str,
        limit: int,
        *,
        query: str | None = None,
        category: str | None = None,
        before_id: int | None = None,
    ) -> list[Row]:
        pattern = None
        if query is not None:
            escaped = query.replace("!", "!!").replace("%", "!%").replace("_", "!_")
            pattern = f"%{escaped}%"
        return connection.execute(
            """
            SELECT m.* FROM memories AS m
            JOIN projects AS p ON p.id = m.project_id
            WHERE p.slug = ? AND (CAST(? AS TEXT) IS NULL OR m.category = ?)
              AND (CAST(? AS TEXT) IS NULL OR lower(m.title) LIKE lower(?) ESCAPE '!'
                   OR lower(m.content) LIKE lower(?) ESCAPE '!')
              AND (CAST(? AS BIGINT) IS NULL OR m.id < ?)
            ORDER BY m.id DESC LIMIT ?
            """,
            (project, category, category, pattern, pattern, pattern, before_id, before_id, limit),
        ).fetchall()
