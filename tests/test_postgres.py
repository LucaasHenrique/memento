import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from agent_memory.database import Database, StorageError
from agent_memory.migrate import import_sqlite
from agent_memory.models import (
    ContextInput,
    ProjectInput,
    SaveCheckpoint,
    SaveMemory,
    SearchInput,
    SummaryInput,
)
from agent_memory.postgres import PostgresDatabase
from agent_memory.semantic import EmbeddingError, SemanticIndex
from agent_memory.services.memory import MemoryService
from scripts.smoke_test import call, client, exercise, local_server


@pytest.fixture
def postgres_dsn() -> Iterator[str]:
    dsn = os.environ.get("AGENT_MEMORY_TEST_POSTGRES_DSN")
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


async def test_postgres_mcp(postgres_dsn: str, tmp_path: Path) -> None:
    with local_server(
        tmp_path / "unused.sqlite",
        environment={"AGENT_MEMORY_POSTGRES_DSN": postgres_dsn},
    ) as url:
        await exercise(url, "mcp-postgres")
        async with client(url) as session:
            hybrid = await call(
                session, "search_memory", project="mcp-postgres", query="checkpoint", mode="hybrid"
            )
            summary = await call(session, "summarize_memories", project="mcp-postgres")
        assert hybrid["mode"] == "text"
        assert (
            summary["derived"] and summary["sources"][0]["memory_id"] == hybrid["memories"][0]["id"]
        )
    assert not (tmp_path / "unused.sqlite").exists()


def memory(project: str = "projeto", title: str = "Credenciais") -> SaveMemory:
    return SaveMemory(
        project=project,
        agent="notebook",
        category="decision",
        title=title,
        content="Renovar o JWT sem pedir senha.",
        request_id="first",
    )


def test_migration_preserves_ids_and_original_database(postgres, tmp_path: Path) -> None:
    sqlite = Database(tmp_path / "source.db")
    sqlite.initialize()
    service = MemoryService(sqlite)
    original = service.save_memory(memory())
    checkpoint = service.save_checkpoint(
        SaveCheckpoint(
            project="projeto",
            agent="notebook",
            summary="Migração",
            completed=["Memória gravada"],
            pending=[],
            blockers=[],
            modified_files=["README.md"],
            next_steps=[],
            dirty_worktree=False,
            request_id="checkpoint",
        )
    )

    assert import_sqlite(sqlite.path, postgres) == {"projects": 1, "memories": 1, "checkpoints": 1}
    postgres.initialize()
    migrated = MemoryService(postgres)
    assert migrated.get_context(ContextInput(project="projeto")).memories == [original]
    assert migrated.get_latest_checkpoint(ProjectInput(project="projeto")).checkpoint == checkpoint
    assert migrated.save_memory(memory()) == original
    assert migrated.save_memory(memory("outro")).id > original.id
    assert migrated.search_memory(SearchInput(project="projeto", query="jwt")).memories == [
        original
    ]
    with pytest.raises(StorageError, match="vazio"):
        import_sqlite(sqlite.path, postgres)
    assert service.get_context(ContextInput(project="projeto")).memories == [original]


def test_migration_rolls_back_invalid_relations(postgres, tmp_path: Path) -> None:
    sqlite = Database(tmp_path / "source.db")
    sqlite.initialize()
    MemoryService(sqlite).save_memory(memory())
    with sqlite3.connect(sqlite.path) as bad_copy:
        bad_copy.execute("UPDATE memories SET project_id = 99")
    with pytest.raises(StorageError):
        import_sqlite(sqlite.path, postgres)
    with postgres.connection() as connection:
        assert (
            connection.execute("SELECT count(*) AS amount FROM projects").fetchone()["amount"] == 0
        )


class FakeEmbedding:
    model = "test"
    revision = "1"
    dimension = 2
    available = True

    def encode(self, text: str, *, query: bool) -> list[float]:
        if not self.available:
            raise EmbeddingError("modelo indisponível")
        return [1.0, 0.0] if query or "JWT" in text else [0.0, 1.0]


def test_semantic_reindex_fallback_filter_and_summary(postgres) -> None:
    embedder = FakeEmbedding()
    index = SemanticIndex(postgres, embedder)
    service = MemoryService(postgres, semantic=index)
    embedder.available = False
    first = service.save_memory(memory())
    assert (
        service.search_memory(SearchInput(project="projeto", query="JWT", mode="hybrid")).mode
        == "text"
    )
    embedder.available = True
    service.save_memory(memory("outro"))
    assert index.reindex("projeto") == (1, 0)
    assert index.reindex("projeto") == (0, 0)
    result = service.search_memory(
        SearchInput(project="projeto", query="sessão", category="decision", mode="hybrid")
    )
    assert result.mode == "hybrid" and result.memories == [first]
    assert not service.search_memory(
        SearchInput(project="projeto", query="sessão", category="note", mode="hybrid")
    ).memories
    summary = service.summarize_memories(SummaryInput(project="projeto"))
    assert summary.derived and [source.memory_id for source in summary.sources] == [first.id]


def test_portuguese_benchmark(postgres) -> None:
    import time

    from agent_memory.semantic import LocalEmbedder

    model_dir = os.environ.get("AGENT_MEMORY_TEST_MODEL_DIR")
    if not model_dir:
        pytest.skip("Pesos do modelo local não configurados para a avaliação")
    samples = [
        ("Sessão JWT", "Use refresh tokens para renovar a sessão sem digitar a senha novamente."),
        (
            "Cópia dos dados",
            "Use a API de backup do SQLite para copiar o banco mesmo com WAL ativo.",
        ),
        ("Fila concorrente", "Uma transação garante que só um agente reserve a tarefa por vez."),
        ("Rede privada", "O notebook usa encaminhamento local por SSH para alcançar a VM Debian."),
        ("Plano de testes", "O pytest executa a suíte em Python com um banco temporário isolado."),
        ("Formatação", "O Ruff verifica formatação e importações dos módulos Python."),
    ]
    cases = [
        ("como renovar a autenticação sem fazer login", 0),
        ("cópia consistente com gravações simultâneas", 1),
        ("impedir que dois trabalhadores peguem o mesmo trabalho", 2),
        ("túnel para acessar a máquina remota", 3),
        ("pytest", 4),
        ("Ruff", 5),
    ]
    service = MemoryService(
        postgres, semantic=SemanticIndex(postgres, LocalEmbedder(Path(model_dir)))
    )
    start = time.perf_counter()
    records = [
        service.save_memory(
            SaveMemory(
                project="benchmark", agent="teste", category="note", title=title, content=content
            )
        )
        for title, content in samples
    ]
    indexing = time.perf_counter() - start
    scores: dict[str, dict[int, int]] = {}
    for mode in ("text", "hybrid"):
        start = time.perf_counter()
        hits = dict.fromkeys((1, 3), 0)
        for query, expected in cases:
            result = service.search_memory(
                SearchInput(project="benchmark", query=query, mode=mode, limit=3)
            )
            if mode == "hybrid":
                assert result.mode == "hybrid"
            for k in hits:
                hits[k] += records[expected] in result.memories[:k]
        scores[mode] = hits
        print(f"{mode}: {hits}; consultas em {time.perf_counter() - start:.3f} s")
    print(f"Indexação de {len(records)} registros em {indexing:.3f} s")
    assert scores["text"] == {1: 2, 3: 2}
