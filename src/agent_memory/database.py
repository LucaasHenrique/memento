import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Protocol

SCHEMA_VERSION = 1

# Cada instrução roda na mesma transação que atualiza user_version.
MIGRATION_1 = (
    """CREATE TABLE projects (
        id INTEGER PRIMARY KEY,
        slug TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE memories (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id),
        agent TEXT NOT NULL,
        category TEXT NOT NULL CHECK (category IN ('decision','discovery','bugfix','note','task')),
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL,
        request_id TEXT,
        UNIQUE (project_id, request_id)
    )""",
    """CREATE TABLE checkpoints (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id),
        agent TEXT NOT NULL,
        summary TEXT NOT NULL,
        completed TEXT NOT NULL,
        pending TEXT NOT NULL,
        blockers TEXT NOT NULL,
        branch TEXT,
        commit_hash TEXT,
        modified_files TEXT NOT NULL,
        next_steps TEXT NOT NULL,
        dirty_worktree INTEGER NOT NULL CHECK (dirty_worktree IN (0, 1)),
        created_at TEXT NOT NULL,
        request_id TEXT,
        UNIQUE (project_id, request_id)
    )""",
    "CREATE INDEX memories_project_id ON memories (project_id, id)",
    "CREATE INDEX memories_project_category_id ON memories (project_id, category, id)",
    "CREATE INDEX checkpoints_project_id ON checkpoints (project_id, id)",
)


class StorageError(RuntimeError):
    """Falha de persistência que pode ser comunicada ao cliente."""


class RequestConflict(ValueError):
    """A chave de idempotência já está associada a outro conteúdo."""

    def __init__(self) -> None:
        super().__init__("request_id já utilizado com dados diferentes neste projeto.")


type Row = sqlite3.Row | dict[str, Any]


class Cursor(Protocol):
    def fetchone(self) -> Row | None: ...
    def fetchall(self) -> list[Row]: ...


class Connection(Protocol):
    def execute(self, query: str, params: tuple[Any, ...] = ()) -> Cursor: ...


class Database:
    supports_vectors = False

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connection(
        self, *, write: bool = False, snapshot: bool = False
    ) -> Iterator[sqlite3.Connection]:
        try:
            with closing(sqlite3.connect(self.path, timeout=5)) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys = ON")
                connection.execute("PRAGMA busy_timeout = 5000")
                with connection:
                    if write:
                        connection.execute("BEGIN IMMEDIATE")
                    elif snapshot:
                        connection.execute("BEGIN")
                    yield connection
        except sqlite3.Error:
            raise StorageError("Falha ao acessar o banco de memória.") from None

    def initialize(self) -> None:
        try:
            missing = []
            for directory in self.path.absolute().parents:
                if directory.exists():
                    break
                missing.append(directory)
            for directory in reversed(missing):
                directory.mkdir(mode=0o700, exist_ok=True)
            descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
            os.close(descriptor)
        except OSError:
            raise StorageError("Falha ao preparar o arquivo do banco de memória.") from None

        with self.connection() as connection:
            mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if mode != "wal":
                raise StorageError("O banco de memória precisa aceitar o modo WAL.")
        with self.connection(write=True) as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in MIGRATION_1:
                    connection.execute(statement)
                connection.execute("PRAGMA user_version = 1")
            elif version != SCHEMA_VERSION:
                raise StorageError("Versão do banco de memória incompatível.")
