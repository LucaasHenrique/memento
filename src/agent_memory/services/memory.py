import json

from agent_memory.database import Database, Row, StorageError
from agent_memory.models import (
    Checkpoint,
    ContextInput,
    ContextResult,
    DerivedSummary,
    HybridResult,
    LatestCheckpoint,
    ListProjectsInput,
    Memory,
    Project,
    ProjectInput,
    ProjectPage,
    SaveCheckpoint,
    SaveMemory,
    SearchInput,
    SearchResult,
    SummaryInput,
    SummarySource,
)
from agent_memory.repositories.checkpoints import ARRAY_FIELDS, CheckpointRepository
from agent_memory.repositories.memories import MemoryRepository
from agent_memory.semantic import EmbeddingError, SemanticIndex, merge_rankings

CONTEXT_CHARACTER_BUDGET = 30_000


def _memory(row: Row, project: str) -> Memory:
    fields = dict(row)
    del fields["project_id"]
    return Memory(project=project, **fields)


def _checkpoint(row: Row | None, project: str) -> Checkpoint | None:
    if row is None:
        return None
    fields = dict(row)
    del fields["project_id"]
    for key in ARRAY_FIELDS:
        fields[key] = json.loads(fields[key])
    fields["dirty_worktree"] = bool(fields["dirty_worktree"])
    return Checkpoint(project=project, **fields)


class MemoryService:
    def __init__(
        self,
        database: Database,
        *,
        default_context: int = 20,
        semantic: SemanticIndex | None = None,
    ) -> None:
        self.database = database
        self.memories = MemoryRepository(database)
        self.checkpoints = CheckpointRepository(database)
        self.default_context = default_context
        self.semantic = semantic

    def save_memory(self, request: SaveMemory) -> Memory:
        row = self.memories.save(request.project, **request.model_dump(exclude={"project"}))
        record = _memory(row, request.project)
        if self.semantic is not None:
            self.semantic.index(record.id, record.title, record.content)
        return record

    def search_memory(self, request: SearchInput) -> SearchResult | HybridResult:
        pool = request.limit + 1 if request.mode == "text" else max(request.limit + 1, 25)
        with self.database.connection() as connection:
            rows = self.memories.find(
                connection,
                request.project,
                pool,
                query=request.query,
                category=request.category,
            )
        if request.mode == "hybrid":
            mode = "text"
            if self.semantic is not None:
                try:
                    candidates = self.semantic.candidates(request, pool)
                    rows = merge_rankings(rows, candidates)
                    if candidates:
                        mode = "hybrid"
                except (EmbeddingError, StorageError):
                    pass
            result = HybridResult(mode=mode, memories=[], has_more=len(rows) > request.limit)
            remaining = CONTEXT_CHARACTER_BUDGET - len(result.model_dump_json()) - 4
            for row in rows[: request.limit]:
                memory = _memory(row, request.project)
                remaining -= len(memory.model_dump_json()) + 1
                if remaining < 0:
                    result.truncated_by_budget = True
                    result.has_more = True
                    break
                result.memories.append(memory)
            return result
        return SearchResult(
            memories=[_memory(row, request.project) for row in rows[: request.limit]],
            has_more=len(rows) > request.limit,
        )

    def summarize_memories(self, request: SummaryInput) -> DerivedSummary:
        with self.database.connection() as connection:
            rows = self.memories.find(connection, request.project, request.limit)
        return DerivedSummary(
            sources=[
                SummarySource(
                    memory_id=row["id"],
                    title=row["title"],
                    excerpt=row["content"][:300] + ("…" if len(row["content"]) > 300 else ""),
                )
                for row in rows
            ]
        )

    def save_checkpoint(self, request: SaveCheckpoint) -> Checkpoint:
        row = self.checkpoints.save(request.project, **request.model_dump(exclude={"project"}))
        checkpoint = _checkpoint(row, request.project)
        assert checkpoint is not None
        return checkpoint

    def get_latest_checkpoint(self, request: ProjectInput) -> LatestCheckpoint:
        with self.database.connection() as connection:
            row = self.checkpoints.latest(connection, request.project)
        return LatestCheckpoint(checkpoint=_checkpoint(row, request.project))

    def get_context(self, request: ContextInput) -> ContextResult:
        limit = self.default_context if request.limit is None else request.limit
        with self.database.connection(snapshot=True) as connection:
            project = connection.execute(
                "SELECT * FROM projects WHERE slug = ?", (request.project,)
            ).fetchone()
            latest = self.checkpoints.latest(connection, request.project)
            rows = self.memories.find(connection, request.project, limit + 1)

        result = ContextResult(
            project=request.project,
            project_metadata=Project(**dict(project)) if project is not None else None,
            latest_checkpoint=_checkpoint(latest, request.project),
            limit=limit,
            count=0,
            memories=[],
            has_more=len(rows) > limit,
            truncated_by_budget=False,
            character_budget=CONTEXT_CHARACTER_BUDGET,
        )
        # Reserve uma margem para alterações na contagem e nos indicadores do envelope.
        remaining = CONTEXT_CHARACTER_BUDGET - len(result.model_dump_json()) - 8
        for row in rows[:limit]:
            entry = _memory(row, request.project)
            remaining -= len(entry.model_dump_json()) + 1
            if remaining < 0:
                result.has_more = True
                result.truncated_by_budget = True
                break
            result.memories.append(entry)
        result.count = len(result.memories)
        return result

    def list_projects(self, request: ListProjectsInput) -> ProjectPage:
        with self.database.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM projects WHERE id > ? ORDER BY id LIMIT ?",
                (request.cursor or 0, request.limit + 1),
            ).fetchall()
        projects = [Project(**dict(row)) for row in rows[: request.limit]]
        return ProjectPage(
            projects=projects,
            next_cursor=projects[-1].id if len(rows) > request.limit else None,
        )
