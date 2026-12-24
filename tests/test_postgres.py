import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from memento import collaboration_models as collaboration
from memento import postgres as postgres_module
from memento.database import Database, RequestConflict, StorageError
from memento.migrate import import_sqlite
from memento.models import (
    ContextInput,
    ProjectInput,
    SaveCheckpoint,
    SaveMemory,
    SearchInput,
    SummaryInput,
)
from memento.postgres import PostgresDatabase
from memento.semantic import EmbeddingError, SemanticIndex
from memento.services.collaboration import CollaborationError, CollaborationService
from memento.services.memory import MemoryService
from scripts.smoke_test import call, client, exercise, local_server


async def test_postgres_mcp(postgres_dsn: str, tmp_path: Path) -> None:
    with local_server(
        tmp_path / "unused.sqlite",
        environment={"MEMENTO_POSTGRES_DSN": postgres_dsn},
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

    from memento.semantic import LocalEmbedder

    model_dir = os.environ.get("MEMENTO_TEST_MODEL_DIR")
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


def _agent(
    service: CollaborationService, name: str, project: str = "coordination"
) -> collaboration.Agent:
    return service.register_agent(
        collaboration.AgentCommand(project=project, agent=name, request_id="register")
    )


def _task(service: CollaborationService, *, request_id: str = "create") -> collaboration.Task:
    return service.create_task(
        collaboration.CreateTaskInput(
            project="coordination",
            agent="first",
            request_id=request_id,
            title="Implement a migration",
            description="Write tests on a dedicated branch.",
            branch="work/migration",
        )
    )


def _claim(task_id: int, agent: str, request_id: str = "claim") -> collaboration.ClaimTaskInput:
    return collaboration.ClaimTaskInput(
        project="coordination",
        task_id=task_id,
        agent=agent,
        request_id=request_id,
    )


def test_collaboration_upgrade_preserves_existing_memories(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = PostgresDatabase(postgres_dsn)
    with monkeypatch.context() as old:
        old.setattr(postgres_module, "POSTGRES_MIGRATIONS", postgres_module.POSTGRES_MIGRATIONS[:1])
        database.initialize()
        original = MemoryService(database).save_memory(memory())
    database.initialize()
    database.initialize()
    assert MemoryService(database).get_context(ContextInput(project=original.project)).memories == [
        original
    ]
    service = CollaborationService(database)
    assert _agent(service, "first").name == "first"
    assert _task(service).status == "pending"
    with database.connection() as connection:
        versions = connection.execute("SELECT version FROM agent_memory_schema ORDER BY version")
        assert [row["version"] for row in versions.fetchall()] == [1, 2, 3, 4, 5]


def test_concurrent_claims_have_one_winner(postgres: PostgresDatabase) -> None:
    service = CollaborationService(postgres)
    for name in ("first", "second"):
        _agent(service, name)
    task = _task(service)
    barrier = Barrier(2)

    def claim(name: str) -> collaboration.TaskLease | None:
        request = _claim(task.id, name)
        barrier.wait(timeout=5)
        try:
            return service.claim_task(request)
        except CollaborationError as exc:
            assert str(exc) == "The task is not available to claim."
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, ("first", "second")))
    (winner,) = [result for result in results if result is not None]
    assert winner.task.status == "in_progress"
    assert winner.task.assignee in {"first", "second"}
    assert service.claim_task(_claim(task.id, winner.task.assignee)) == winner
    audit = service.list_task_events(collaboration.EventListInput(project=task.project))
    assert [entry.kind for entry in audit.events] == ["created", "claimed"]


def test_leases_renew_expire_and_fence_a_reassigned_agent(postgres: PostgresDatabase) -> None:
    service = CollaborationService(postgres)
    for name in ("first", "second"):
        _agent(service, name)
    task = _task(service)
    first = service.claim_task(_claim(task.id, "first"))
    heartbeat = collaboration.HeartbeatInput(
        project=task.project,
        agent="first",
        request_id="extend",
        task_id=task.id,
        lease_id=first.lease_id,
        lease_seconds=900,
    )
    renewed = service.heartbeat(heartbeat)
    assert renewed.lease.lease_id == first.lease_id
    assert renewed.lease.task.lease_expires_at > first.task.lease_expires_at
    assert service.heartbeat(heartbeat) == renewed

    with postgres.connection(write=True) as connection:
        connection.execute(
            "UPDATE tasks SET lease_expires_at = clock_timestamp() - interval '1 second' "
            "WHERE id = ?",
            (task.id,),
        )

    claimable = service.list_tasks(
        collaboration.TaskListInput(project=task.project, claimable_only=True)
    )
    assert [item.id for item in claimable.tasks] == [task.id]
    stale = collaboration.CompleteTaskInput(
        project=task.project,
        agent="first",
        request_id="finish",
        task_id=task.id,
        lease_id=first.lease_id,
    )
    with pytest.raises(CollaborationError, match="not active"):
        service.complete_task(stale)
    with pytest.raises(CollaborationError, match="not active"):
        service.heartbeat(heartbeat.model_copy(update={"request_id": "stale-heartbeat"}))

    next_claim = service.claim_task(_claim(task.id, "second"))
    assert next_claim.lease_id != first.lease_id
    with pytest.raises(CollaborationError, match="not active"):
        service.complete_task(stale)
    with pytest.raises(CollaborationError, match="not active"):
        service.complete_task(stale.model_copy(update={"agent": "second"}))

    finish = stale.model_copy(
        update={"agent": "second", "lease_id": next_claim.lease_id, "note": "Tests passed"}
    )
    completed = service.complete_task(finish)
    assert completed.status == "completed" and completed.assignee is None
    assert service.complete_task(finish) == completed
    with pytest.raises(RequestConflict):
        service.complete_task(finish.model_copy(update={"outcome": "failed"}))
    with pytest.raises(CollaborationError, match="not available"):
        service.claim_task(_claim(task.id, "first", request_id="closed"))
    timeline = service.list_task_events(
        collaboration.EventListInput(project=task.project, task_id=task.id)
    )
    assert [event.kind for event in timeline.events] == [
        "created",
        "claimed",
        "renewed",
        "lease_expired",
        "claimed",
        "completed",
    ]
    assert timeline.events[-1].detail == "Tests passed"


@pytest.mark.parametrize("outcome", ["failed", "cancelled"])
def test_release_and_terminal_states(postgres: PostgresDatabase, outcome: str) -> None:
    service = CollaborationService(postgres)
    _agent(service, "first")
    task = _task(service)
    first = service.claim_task(_claim(task.id, "first"))
    release = collaboration.LeaseCommand(
        project=task.project,
        agent="first",
        request_id="release",
        task_id=task.id,
        lease_id=first.lease_id,
    )
    released = service.release_task(release)
    assert released.status == "pending" and released.lease_expires_at is None
    assert service.release_task(release) == released
    second = service.claim_task(_claim(task.id, "first", request_id="new-claim"))
    with pytest.raises(CollaborationError, match="not active"):
        service.release_task(release.model_copy(update={"request_id": "stale-release"}))
    result = service.complete_task(
        collaboration.CompleteTaskInput(
            project=task.project,
            agent="first",
            request_id="end",
            task_id=task.id,
            lease_id=second.lease_id,
            outcome=outcome,
        )
    )
    assert result.status == outcome


def test_tasks_and_messages_are_project_scoped_and_paginated(postgres: PostgresDatabase) -> None:
    service = CollaborationService(postgres)
    assert _agent(service, "first") == _agent(service, "first")
    _agent(service, "second")
    _agent(service, "third")
    _agent(service, "first", project="elsewhere")
    task = _task(service)
    assert _task(service) == task
    following = _task(service, request_id="next")
    first_page = service.list_tasks(collaboration.TaskListInput(project=task.project, limit=1))
    assert first_page.tasks == [task] and first_page.next_cursor == task.id
    second_page = service.list_tasks(
        collaboration.TaskListInput(
            project=task.project,
            cursor=first_page.next_cursor,
            limit=1,
        )
    )
    assert second_page.tasks == [following] and second_page.next_cursor is None
    with pytest.raises(CollaborationError, match="No such task"):
        service.claim_task(_claim(task.id, "first").model_copy(update={"project": "elsewhere"}))
    with pytest.raises(CollaborationError, match="not registered"):
        service.claim_task(_claim(task.id, "unknown"))

    request = collaboration.SendMessageInput(
        project=task.project,
        task_id=task.id,
        agent="first",
        recipient="second",
        message="Your branch is ready.",
        request_id="send",
    )
    sent = service.send_message(request)
    assert service.send_message(request) == sent
    with pytest.raises(RequestConflict):
        service.send_message(request.model_copy(update={"message": "Different"}))
    filters = collaboration.EventListInput(project=task.project, task_id=task.id)
    public = service.list_task_events(filters)
    assert [event.kind for event in public.events] == ["created"]
    received = service.list_task_events(filters.model_copy(update={"agent": "second", "limit": 1}))
    assert received.next_cursor == public.events[0].id
    assert service.list_task_events(
        filters.model_copy(update={"agent": "second", "cursor": received.next_cursor})
    ).events == [sent]
    assert service.list_task_events(filters.model_copy(update={"agent": "third"})) == public
    assert (
        service.list_task_events(filters.model_copy(update={"project": "elsewhere"})).events == []
    )


async def test_collaboration_tools_over_mcp(postgres_dsn: str, tmp_path: Path) -> None:
    with local_server(
        tmp_path / "unused.sqlite", environment={"MEMENTO_POSTGRES_DSN": postgres_dsn}
    ) as url:
        project = "coordination-mcp"
        async with client(url) as first, client(url) as second:
            await call(
                first, "register_agent", project=project, agent="first", request_id="register"
            )
            await call(
                second, "register_agent", project=project, agent="second", request_id="register"
            )
            task = await call(
                first,
                "create_task",
                project=project,
                agent="first",
                request_id="create",
                title="Create tests",
                description="Verify the isolated worker",
            )
            lease = await call(
                second,
                "claim_task",
                project=project,
                agent="second",
                request_id="claim",
                task_id=task["id"],
            )
            busy = await first.call_tool(
                "claim_task",
                dict(
                    project=project,
                    agent="first",
                    request_id="claim",
                    task_id=task["id"],
                ),
            )
            assert busy.is_error and "not available" in busy.content[0].text
            result = await call(
                second,
                "complete_task",
                project=project,
                agent="second",
                request_id="finish",
                task_id=task["id"],
                lease_id=lease["lease_id"],
            )
            assert result["status"] == "completed"
            page = await call(first, "list_tasks", project=project, status="completed")
            assert page["tasks"] == [result]
