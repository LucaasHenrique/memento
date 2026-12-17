import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from memento.config import ConfigurationError, Settings
from memento.database import Database, RequestConflict, StorageError
from memento.repositories.memories import MemoryRepository


def test_initialize_and_reopen(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "data" / "memory.db"
    db = Database(path)
    db.initialize()
    MemoryRepository(db).save(
        "um", agent="codex", category="note", title="ação", content="Olá", request_id=None
    )
    reopened = Database(path)
    reopened.initialize()
    with reopened.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        memories = MemoryRepository(reopened)
        assert memories.find(connection, "um", 10)[0]["content"] == "Olá"
        assert memories.find(connection, "dois", 10) == []
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700


def test_foreign_key_and_atomic_rollback(tmp_path: Path) -> None:
    db = Database(tmp_path / "memory.db")
    db.initialize()
    with pytest.raises(StorageError, match="Falha ao acessar"):
        with db.connection(write=True) as connection:
            connection.execute("INSERT INTO projects VALUES (?, ?, ?, ?)", (1, "a", "a", "utc"))
            with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
                connection.execute(
                    "INSERT INTO memories VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (1, 99, "agent", "note", "title", "content", "utc", None),
                )
            raise sqlite3.OperationalError("transação interrompida")
    with db.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")


def test_concurrent_writes_and_idempotency(tmp_path: Path) -> None:
    db = Database(tmp_path / "memory.db")
    db.initialize()
    repo = MemoryRepository(db)

    def save(i: int) -> int:
        return repo.save(
            "shared", agent="a", category="note", title=str(i), content="Olá", request_id=str(i)
        )["id"]

    with ThreadPoolExecutor(max_workers=8) as workers:
        ids = list(workers.map(save, list(range(32)) * 2))
    assert ids[:32] == ids[32:]
    with db.connection() as connection:
        rows = repo.find(connection, "shared", 50)
        assert [row["id"] for row in rows] == sorted(set(ids), reverse=True)
        assert len(rows) == 32
    with pytest.raises(RequestConflict):
        repo.save(
            "shared", agent="a", category="note", title="mudou", content="Olá", request_id="1"
        )


@pytest.mark.parametrize(
    "env",
    [
        {"MEMENTO_PORT": "65536"},
        {"MEMENTO_PORT": "x"},
        {"MEMENTO_DB": ":memory:"},
        {"MEMENTO_HOST": "example.com"},
        {"MEMENTO_LOG_LEVEL": "INVALID"},
        {"MEMENTO_MAX_CONTEXT": "51"},
    ],
)
def test_invalid_configuration(env: dict[str, str]) -> None:
    with pytest.raises(ConfigurationError):
        Settings.from_env(env)


def test_settings_defaults_and_overrides() -> None:
    assert Settings.from_env({}) == Settings()
    assert Settings.from_env({"MEMENTO_PORT": "9000", "MEMENTO_LOG_LEVEL": "debug"}) == (
        Settings(port=9000, log_level="DEBUG")
    )


def test_postgres_password_file(tmp_path: Path) -> None:
    secret = tmp_path / "password"
    secret.write_text("example password 'with spaces'\n")
    settings = Settings.from_env(
        {
            "MEMENTO_POSTGRES_DSN": "host=localhost dbname=memento",
            "MEMENTO_POSTGRES_PASSWORD_FILE": str(secret),
        }
    )
    assert settings.postgres_password == "example password 'with spaces'"
    assert settings.postgres_password not in repr(settings)


@pytest.mark.parametrize("password", [None, "", "line-one\nline-two\n"])
def test_invalid_postgres_password_file(tmp_path: Path, password: str | None) -> None:
    secret = tmp_path / "password"
    if password is not None:
        secret.write_text(password)
    with pytest.raises(ConfigurationError, match="PostgreSQL password file"):
        Settings.from_env(
            {
                "MEMENTO_POSTGRES_DSN": "host=localhost dbname=memento",
                "MEMENTO_POSTGRES_PASSWORD_FILE": str(secret),
            }
        )


def test_postgres_password_file_requires_dsn() -> None:
    with pytest.raises(ConfigurationError, match="requires a PostgreSQL DSN"):
        Settings.from_env({"MEMENTO_POSTGRES_PASSWORD_FILE": "/secret/test"})


def test_environment_after_rename() -> None:
    settings = Settings.from_env(
        {
            "AGENT_MEMORY_PORT": "9000",
            "MEMENTO_PORT": "9001",
            "AGENT_MEMORY_MAX_CONTEXT": "17",
            "AGENT_MEMORY_POSTGRES_DSN": "host=postgres dbname=agent_memory",
        }
    )
    assert settings.port == 9001
    assert settings.max_context == 17
    assert settings.postgres_dsn == "host=postgres dbname=agent_memory"
