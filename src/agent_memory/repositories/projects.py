from datetime import UTC, datetime

from agent_memory.database import Connection, RequestConflict, Row, StorageError


def timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def ensure_project(connection: Connection, slug: str, created_at: str) -> int:
    connection.execute(
        "INSERT INTO projects (slug, name, created_at) VALUES (?, ?, ?) "
        "ON CONFLICT (slug) DO NOTHING",
        (slug, slug, created_at),
    )
    row = connection.execute("SELECT id FROM projects WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        raise StorageError("Falha ao localizar o projeto recém-criado.")
    return row["id"]


def verify_retry(row: Row | None, payload: dict[str, object]) -> Row:
    if row is None:
        raise StorageError("Falha ao recuperar a gravação original.")
    if any(row[key] != value for key, value in payload.items()):
        raise RequestConflict()
    return row
