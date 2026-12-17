from typing import Annotated, Literal

from pydantic import Field

from memento.models import Checkpoint, Contract, Memory, ProjectCursor, ProjectInput

ProjectRole = Literal["reader", "writer", "admin"]


class IdentityResult(Contract):
    issuer: str
    subject: str
    agent: str


class ExportInput(ProjectInput):
    resource: Literal["memories", "checkpoints"]
    cursor: ProjectCursor | None = None
    limit: Annotated[int, Field(ge=1, le=10)] = 10


class ExportPage(Contract):
    records: list[Memory | Checkpoint]
    next_cursor: ProjectCursor | None


class DeleteInput(ProjectInput):
    memory_id: ProjectCursor
    confirm: Literal[True]


class DeleteResult(Contract):
    deleted: bool


class RetentionInput(ProjectInput):
    days: Annotated[int, Field(ge=1, le=3650)] | None


class RetentionResult(Contract):
    days: int | None


class PurgeInput(ProjectInput):
    limit: Annotated[int, Field(ge=1, le=100)] = 50
    dry_run: bool = True


class PurgeResult(Contract):
    eligible: int
    deleted: int
    has_more: bool


class ProjectMetrics(Contract):
    memories: int
    checkpoints: int
    tasks: int
    agents: int
    allowed_requests: int
    denied_requests: int
