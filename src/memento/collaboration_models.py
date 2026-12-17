from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from memento.models import (
    Contract,
    ProjectCursor,
    ProjectInput,
    ResultLimit,
    ShortText,
    Slug,
    Summary,
)

TaskState = Literal["pending", "in_progress", "completed", "failed", "cancelled"]
TaskOutcome = Literal["completed", "failed", "cancelled"]
EventKind = Literal[
    "created",
    "claimed",
    "lease_expired",
    "renewed",
    "released",
    "completed",
    "failed",
    "cancelled",
    "message",
]
LeaseId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
LeaseSeconds = Annotated[int, Field(ge=1, le=3600)]


class AgentCommand(ProjectInput):
    agent: ShortText
    request_id: ShortText


class HeartbeatInput(AgentCommand):
    task_id: ProjectCursor | None = None
    lease_id: LeaseId | None = None
    lease_seconds: LeaseSeconds | None = None

    @model_validator(mode="after")
    def validate_lease(self) -> Self:
        if (self.task_id is None) != (self.lease_id is None):
            raise ValueError("Provide task_id and lease_id together.")
        if self.lease_seconds is not None and self.lease_id is None:
            raise ValueError("Lease renewal requires task_id and lease_id.")
        return self


class CreateTaskInput(AgentCommand):
    title: ShortText
    description: Summary
    branch: ShortText | None = None


class ClaimTaskInput(AgentCommand):
    task_id: ProjectCursor
    lease_seconds: LeaseSeconds = 300


class LeaseCommand(AgentCommand):
    task_id: ProjectCursor
    lease_id: LeaseId
    note: Summary | None = None


class CompleteTaskInput(LeaseCommand):
    outcome: TaskOutcome = "completed"


class SendMessageInput(AgentCommand):
    recipient: ShortText
    message: Summary
    task_id: ProjectCursor | None = None


class TaskListInput(ProjectInput):
    status: TaskState | None = None
    claimable_only: bool = False
    cursor: ProjectCursor | None = None
    limit: ResultLimit = 20


class EventListInput(ProjectInput):
    agent: ShortText | None = None
    task_id: ProjectCursor | None = None
    cursor: ProjectCursor | None = None
    limit: ResultLimit = 20


class Agent(Contract):
    project: Slug
    name: str
    registered_at: datetime
    last_seen_at: datetime


class Task(Contract):
    project: Slug
    id: int
    title: str
    description: str
    branch: str | None
    status: TaskState
    created_by: str
    assignee: str | None
    lease_expires_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TaskLease(Contract):
    task: Task
    lease_id: LeaseId


class HeartbeatResult(Contract):
    agent: Agent
    lease: TaskLease | None


class TaskEvent(Contract):
    project: Slug
    id: int
    task_id: int | None
    kind: EventKind
    actor: str
    recipient: str | None
    previous_status: TaskState | None
    status: TaskState | None
    detail: str | None
    created_at: datetime


class TaskPage(Contract):
    tasks: list[Task]
    next_cursor: ProjectCursor | None


class EventPage(Contract):
    events: list[TaskEvent]
    next_cursor: ProjectCursor | None
