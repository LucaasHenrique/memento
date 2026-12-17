import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from memento.database import Database
from memento.postgres import PostgresDatabase
from memento.services.memory import MemoryService


@pytest.fixture
def service(tmp_path: Path) -> MemoryService:
    database = Database(tmp_path / "memory.db")
    database.initialize()
    return MemoryService(database)


@pytest.fixture
def postgres_dsn() -> Iterator[str]:
    dsn = os.environ.get("MEMENTO_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("PostgreSQL de teste não configurado")
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    schema = f"test_{uuid4().hex}"
    identifier = sql.Identifier(schema)
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        try:
            yield make_conninfo(dsn, options=f"-csearch_path={schema},public")
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))


@pytest.fixture
def postgres(postgres_dsn: str) -> PostgresDatabase:
    database = PostgresDatabase(postgres_dsn)
    database.initialize()
    return database
