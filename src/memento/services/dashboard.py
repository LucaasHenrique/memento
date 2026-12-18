from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime

from memento.access_models import ProjectMetrics, ProjectRole
from memento.models import (
    Category,
    Checkpoint,
    Contract,
    Memory,
    ProjectCursor,
    ProjectInput,
    ResultLimit,
    ShortText,
)
from memento.postgres import PostgresDatabase
from memento.repositories.memories import MemoryRepository
from memento.services.memory import _checkpoint, _memory

HEARTBEAT_SECONDS = 120
TimelineKind = Literal["memory", "checkpoint", "task_event"]


class Overview(Contract):
    role: ProjectRole
    metrics: ProjectMetrics | None


class RecordListInput(ProjectInput):
    cursor: ProjectCursor | None = None
    limit: ResultLimit = 20


class MemoryListInput(RecordListInput):
    query: ShortText | None = None
    category: Category | None = None


class MemoryPage(Contract):
    records: list[Memory]
    next_cursor: int | None


class CheckpointPage(Contract):
    records: list[Checkpoint]
    next_cursor: int | None


class AgentListInput(ProjectInput):
    cursor: ShortText | None = None
    limit: ResultLimit = 20


class AgentPresence(Contract):
    name: str
    last_seen_at: datetime
    observed_at: datetime
    active_until: datetime
    active: bool


class AgentPresencePage(Contract):
    records: list[AgentPresence]
    next_cursor: str | None


class TimelineCursor(Contract):
    created_at: AwareDatetime
    kind: TimelineKind
    id: ProjectCursor


class TimelineInput(ProjectInput):
    cursor: TimelineCursor | None = None
    kind: TimelineKind | None = None
    limit: ResultLimit = 20


class TimelineEntry(TimelineCursor):
    title: str
    detail: str | None
    actor: str


class TimelinePage(Contract):
    records: list[TimelineEntry]
    next_cursor: TimelineCursor | None


class DashboardService:
    def __init__(self, database: PostgresDatabase) -> None:
        self.database = database
        self.memory = MemoryRepository(database)

    def memories(self, request: MemoryListInput) -> MemoryPage:
        with self.database.connection() as connection:
            rows = self.memory.find(
                connection,
                request.project,
                request.limit + 1,
                query=request.query,
                category=request.category,
                before_id=request.cursor,
            )
        return MemoryPage(
            records=[_memory(row, request.project) for row in rows[: request.limit]],
            next_cursor=rows[request.limit - 1]["id"] if len(rows) > request.limit else None,
        )

    def checkpoints(self, request: RecordListInput) -> CheckpointPage:
        with self.database.connection() as connection:
            rows = connection.execute(
                """SELECT c.* FROM checkpoints c JOIN projects p ON p.id = c.project_id
                   WHERE p.slug = ? AND (CAST(? AS bigint) IS NULL OR c.id < ?)
                   ORDER BY c.id DESC LIMIT ?""",
                (request.project, request.cursor, request.cursor, request.limit + 1),
            ).fetchall()
        records = []
        for row in rows[: request.limit]:
            checkpoint = _checkpoint(row, request.project)
            assert checkpoint is not None
            records.append(checkpoint)
        return CheckpointPage(
            records=records,
            next_cursor=rows[request.limit - 1]["id"] if len(rows) > request.limit else None,
        )

    def agents(self, request: AgentListInput) -> AgentPresencePage:
        with self.database.connection() as connection:
            rows = connection.execute(
                """SELECT a.name, a.last_seen_at,
                          statement_timestamp() AS observed_at,
                          a.last_seen_at + make_interval(secs => ?) AS active_until,
                          a.last_seen_at BETWEEN
                              statement_timestamp() - make_interval(secs => ?)
                              AND statement_timestamp() AS active
                   FROM agents a JOIN projects p ON p.id = a.project_id
                   WHERE p.slug = ? AND (CAST(? AS text) IS NULL OR a.name > ?)
                   ORDER BY a.name LIMIT ?""",
                (
                    HEARTBEAT_SECONDS,
                    HEARTBEAT_SECONDS,
                    request.project,
                    request.cursor,
                    request.cursor,
                    request.limit + 1,
                ),
            ).fetchall()
        return AgentPresencePage(
            records=[AgentPresence(**dict(row)) for row in rows[: request.limit]],
            next_cursor=rows[request.limit - 1]["name"] if len(rows) > request.limit else None,
        )

    def timeline(self, request: TimelineInput, agent: str) -> TimelinePage:
        cursor = request.cursor
        with self.database.connection() as connection:
            rows = connection.execute(
                """WITH project AS (SELECT id FROM projects WHERE slug = ?), activity AS (
                       SELECT m.id, m.created_at::timestamptz AS created_at, 'memory' AS kind,
                              m.title, left(m.content, 240) AS detail, m.agent AS actor
                       FROM memories m JOIN project p ON p.id = m.project_id
                       UNION ALL
                       SELECT c.id, c.created_at::timestamptz, 'checkpoint',
                              'Checkpoint', left(c.summary, 240), c.agent
                       FROM checkpoints c JOIN project p ON p.id = c.project_id
                       UNION ALL
                       SELECT e.id, e.created_at, 'task_event', replace(e.kind, '_', ' '),
                              left(e.detail, 240), e.actor
                       FROM task_events e JOIN project p ON p.id = e.project_id
                       WHERE e.kind <> 'message' OR e.actor = ? OR e.recipient = ?
                   )
                   SELECT * FROM activity
                   WHERE (CAST(? AS text) IS NULL OR kind = ?)
                     AND (CAST(? AS timestamptz) IS NULL OR
                          (created_at, kind, id) < (?, ?, ?))
                   ORDER BY created_at DESC, kind DESC, id DESC LIMIT ?""",
                (
                    request.project,
                    agent,
                    agent,
                    request.kind,
                    request.kind,
                    cursor.created_at if cursor else None,
                    cursor.created_at if cursor else None,
                    cursor.kind if cursor else None,
                    cursor.id if cursor else None,
                    request.limit + 1,
                ),
            ).fetchall()
        records = [TimelineEntry(**dict(row)) for row in rows[: request.limit]]
        next_cursor = None
        if len(rows) > request.limit:
            last = records[-1]
            next_cursor = TimelineCursor(created_at=last.created_at, kind=last.kind, id=last.id)
        return TimelinePage(records=records, next_cursor=next_cursor)
