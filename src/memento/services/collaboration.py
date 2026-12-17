import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import uuid4

from memento.collaboration_models import (
    Agent,
    AgentCommand,
    ClaimTaskInput,
    CompleteTaskInput,
    CreateTaskInput,
    EventKind,
    EventListInput,
    EventPage,
    HeartbeatInput,
    HeartbeatResult,
    LeaseCommand,
    SendMessageInput,
    Task,
    TaskEvent,
    TaskLease,
    TaskListInput,
    TaskPage,
    TaskState,
)
from memento.database import Connection, RequestConflict, Row
from memento.models import Contract
from memento.postgres import PostgresDatabase
from memento.repositories.projects import ensure_project, timestamp


class CollaborationError(ValueError):
    """A collaboration command could not be applied."""


@dataclass(frozen=True, slots=True)
class ProjectWrite:
    connection: Connection
    project_id: int
    now: datetime

    def task(self, task_id: int) -> Row:
        row = self.connection.execute(
            "SELECT * FROM tasks WHERE project_id = ? AND id = ?", (self.project_id, task_id)
        ).fetchone()
        if row is None:
            raise CollaborationError("No such task in this project.")
        return row

    def active_lease(self, task_id: int, agent: str, lease_id: str) -> Row:
        row = self.task(task_id)
        if (
            row["status"] != "in_progress"
            or row["assignee"] != agent
            or row["lease_id"].hex != lease_id
            or row["lease_expires_at"] <= self.now
        ):
            raise CollaborationError("The supplied lease is not active for this agent.")
        return row

    def event(
        self,
        task_id: int | None,
        kind: EventKind,
        actor: str,
        *,
        previous_status: TaskState | None = None,
        status: TaskState | None = None,
        recipient: str | None = None,
        detail: str | None = None,
    ) -> Row:
        row = self.connection.execute(
            """
            INSERT INTO task_events (project_id, task_id, kind, actor, previous_status,
                                     status, recipient, detail)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING *
            """,
            (self.project_id, task_id, kind, actor, previous_status, status, recipient, detail),
        ).fetchone()
        assert row is not None
        return row


def _record[Result: Contract](model: type[Result], project: str, row: Row) -> Result:
    fields = {field: row[field] for field in model.model_fields if field != "project"}
    return model(project=project, **fields)


def _require_agent(connection: Connection, project_id: int, agent: str) -> None:
    if (
        connection.execute(
            "SELECT 1 FROM agents WHERE project_id = ? AND name = ?", (project_id, agent)
        ).fetchone()
        is None
    ):
        raise CollaborationError("The agent is not registered in this project.")


class CollaborationService:
    def __init__(self, database: PostgresDatabase) -> None:
        self.database = database

    def _write[Result: Contract](
        self,
        name: str,
        request: AgentCommand,
        result_type: type[Result],
        operation: Callable[[ProjectWrite], Result],
        *,
        registering: bool = False,
    ) -> Result:
        payload = request.model_dump_json(exclude={"request_id"})
        fingerprint = sha256(payload.encode()).hexdigest()
        with self.database.connection(write=True) as connection:
            if registering:
                ensure_project(connection, request.project, timestamp())
            # One writer per project keeps state, audit events, and retries in one transaction.
            row = connection.execute(
                "SELECT id FROM projects WHERE slug = ? FOR NO KEY UPDATE", (request.project,)
            ).fetchone()
            if row is None:
                raise CollaborationError("No such project. Register the agent first.")
            project_id = row["id"]
            key = (project_id, request.agent, name, request.request_id)
            original = connection.execute(
                """SELECT fingerprint, result FROM collaboration_requests
                   WHERE project_id = ? AND actor = ? AND operation = ? AND request_id = ?""",
                key,
            ).fetchone()
            if original is not None:
                if original["fingerprint"] != fingerprint:
                    raise RequestConflict()
                return result_type.model_validate_json(json.dumps(original["result"]))
            if not registering:
                _require_agent(connection, project_id, request.agent)
            clock = connection.execute("SELECT clock_timestamp() AS now").fetchone()
            assert clock is not None
            result = operation(ProjectWrite(connection, project_id, clock["now"]))
            connection.execute(
                """INSERT INTO collaboration_requests
                       (project_id, actor, operation, request_id, fingerprint, result)
                   VALUES (?, ?, ?, ?, ?, CAST(? AS jsonb))""",
                (*key, fingerprint, result.model_dump_json()),
            )
            return result

    def register_agent(self, request: AgentCommand) -> Agent:
        def register(write: ProjectWrite) -> Agent:
            row = write.connection.execute(
                """INSERT INTO agents (project_id, name, registered_at, last_seen_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT (project_id, name) DO UPDATE
                       SET last_seen_at = excluded.last_seen_at
                   RETURNING *""",
                (write.project_id, request.agent, write.now, write.now),
            ).fetchone()
            assert row is not None
            return _record(Agent, request.project, row)

        return self._write("register_agent", request, Agent, register, registering=True)

    def heartbeat(self, request: HeartbeatInput) -> HeartbeatResult:
        def signal(write: ProjectWrite) -> HeartbeatResult:
            lease = None
            if request.task_id is not None and request.lease_id is not None:
                task = write.active_lease(request.task_id, request.agent, request.lease_id)
                seconds = request.lease_seconds or task["lease_seconds"]
                renewed = write.connection.execute(
                    """UPDATE tasks SET lease_expires_at = ?, lease_seconds = ?, updated_at = ?
                       WHERE project_id = ? AND id = ? RETURNING *""",
                    (
                        write.now + timedelta(seconds=seconds),
                        seconds,
                        write.now,
                        write.project_id,
                        request.task_id,
                    ),
                ).fetchone()
                assert renewed is not None
                write.event(
                    request.task_id,
                    "renewed",
                    request.agent,
                    previous_status="in_progress",
                    status="in_progress",
                )
                lease = TaskLease(
                    task=_record(Task, request.project, renewed), lease_id=request.lease_id
                )
            agent = write.connection.execute(
                "UPDATE agents SET last_seen_at = ? WHERE project_id = ? AND name = ? RETURNING *",
                (write.now, write.project_id, request.agent),
            ).fetchone()
            assert agent is not None
            return HeartbeatResult(agent=_record(Agent, request.project, agent), lease=lease)

        return self._write("heartbeat", request, HeartbeatResult, signal)

    def create_task(self, request: CreateTaskInput) -> Task:
        def create(write: ProjectWrite) -> Task:
            row = write.connection.execute(
                """INSERT INTO tasks (project_id, title, description, branch, status,
                                      created_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'pending', ?, ?, ?) RETURNING *""",
                (
                    write.project_id,
                    request.title,
                    request.description,
                    request.branch,
                    request.agent,
                    write.now,
                    write.now,
                ),
            ).fetchone()
            assert row is not None
            write.event(row["id"], "created", request.agent, status="pending")
            return _record(Task, request.project, row)

        return self._write("create_task", request, Task, create)

    def claim_task(self, request: ClaimTaskInput) -> TaskLease:
        def claim(write: ProjectWrite) -> TaskLease:
            task = write.task(request.task_id)
            status = task["status"]
            if status == "in_progress" and task["lease_expires_at"] <= write.now:
                write.event(
                    request.task_id,
                    "lease_expired",
                    task["assignee"],
                    previous_status="in_progress",
                    status="pending",
                )
                status = "pending"
            if status != "pending":
                raise CollaborationError("The task is not available to claim.")
            lease = uuid4()
            row = write.connection.execute(
                """UPDATE tasks SET status = 'in_progress', assignee = ?, lease_id = ?,
                                    lease_expires_at = ?, lease_seconds = ?, updated_at = ?
                   WHERE project_id = ? AND id = ? RETURNING *""",
                (
                    request.agent,
                    lease,
                    write.now + timedelta(seconds=request.lease_seconds),
                    request.lease_seconds,
                    write.now,
                    write.project_id,
                    request.task_id,
                ),
            ).fetchone()
            assert row is not None
            write.event(
                request.task_id,
                "claimed",
                request.agent,
                previous_status="pending",
                status="in_progress",
            )
            return TaskLease(task=_record(Task, request.project, row), lease_id=lease.hex)

        return self._write("claim_task", request, TaskLease, claim)

    def _close_lease(
        self, name: str, request: LeaseCommand, status: TaskState, kind: EventKind
    ) -> Task:
        def close(write: ProjectWrite) -> Task:
            write.active_lease(request.task_id, request.agent, request.lease_id)
            row = write.connection.execute(
                """UPDATE tasks SET status = ?, assignee = NULL, lease_id = NULL,
                                    lease_expires_at = NULL, lease_seconds = NULL, updated_at = ?
                   WHERE project_id = ? AND id = ? RETURNING *""",
                (status, write.now, write.project_id, request.task_id),
            ).fetchone()
            assert row is not None
            write.event(
                request.task_id,
                kind,
                request.agent,
                previous_status="in_progress",
                status=status,
                detail=request.note,
            )
            return _record(Task, request.project, row)

        return self._write(name, request, Task, close)

    def release_task(self, request: LeaseCommand) -> Task:
        return self._close_lease("release_task", request, "pending", "released")

    def complete_task(self, request: CompleteTaskInput) -> Task:
        return self._close_lease("complete_task", request, request.outcome, request.outcome)

    def send_message(self, request: SendMessageInput) -> TaskEvent:
        def send(write: ProjectWrite) -> TaskEvent:
            _require_agent(write.connection, write.project_id, request.recipient)
            if request.task_id is not None:
                write.task(request.task_id)
            event = write.event(
                request.task_id,
                "message",
                request.agent,
                recipient=request.recipient,
                detail=request.message,
            )
            return _record(TaskEvent, request.project, event)

        return self._write("send_message", request, TaskEvent, send)

    def list_tasks(self, request: TaskListInput) -> TaskPage:
        with self.database.connection() as connection:
            rows = connection.execute(
                """SELECT t.* FROM tasks t JOIN projects p ON p.id = t.project_id
                   WHERE p.slug = ? AND t.id > ? AND (CAST(? AS text) IS NULL OR t.status = ?)
                     AND (NOT ? OR t.status = 'pending' OR t.lease_expires_at <= clock_timestamp())
                   ORDER BY t.id LIMIT ?""",
                (
                    request.project,
                    request.cursor or 0,
                    request.status,
                    request.status,
                    request.claimable_only,
                    request.limit + 1,
                ),
            ).fetchall()
        return TaskPage(
            tasks=[_record(Task, request.project, row) for row in rows[: request.limit]],
            next_cursor=rows[request.limit - 1]["id"] if len(rows) > request.limit else None,
        )

    def list_task_events(self, request: EventListInput) -> EventPage:
        with self.database.connection() as connection:
            rows = connection.execute(
                """SELECT e.* FROM task_events e JOIN projects p ON p.id = e.project_id
                   WHERE p.slug = ? AND e.id > ?
                     AND (CAST(? AS bigint) IS NULL OR e.task_id = ?)
                     AND (e.kind <> 'message' OR e.actor = ? OR e.recipient = ?)
                   ORDER BY e.id LIMIT ?""",
                (
                    request.project,
                    request.cursor or 0,
                    request.task_id,
                    request.task_id,
                    request.agent,
                    request.agent,
                    request.limit + 1,
                ),
            ).fetchall()
        return EventPage(
            events=[_record(TaskEvent, request.project, row) for row in rows[: request.limit]],
            next_cursor=rows[request.limit - 1]["id"] if len(rows) > request.limit else None,
        )
