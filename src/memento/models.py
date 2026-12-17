import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

_UNSUPPORTED_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")


def valid_text(value: str) -> str:
    if _UNSUPPORTED_TEXT.search(value):
        raise ValueError("Texto contém caracteres de controle ou Unicode inválido.")
    return value


def relative_file(value: str) -> str:
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if (
        not value.strip()
        or not posix.parts
        or posix.is_absolute()
        or windows.anchor
        or "\\" in value
    ):
        raise ValueError("Informe um caminho relativo ao repositório, com barras '/'.")
    if ".." in posix.parts:
        raise ValueError("O caminho não pode conter '..'.")
    return value


Category = Literal["decision", "discovery", "bugfix", "note", "task"]
Slug = Annotated[
    str, StringConstraints(min_length=1, max_length=80, pattern=r"^[a-z0-9][a-z0-9._-]*$")
]
ShortText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(valid_text),
]
Body = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000),
    AfterValidator(valid_text),
]
Summary = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
    AfterValidator(valid_text),
]
Item = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=240),
    AfterValidator(valid_text),
]
File = Annotated[
    str,
    StringConstraints(min_length=1, max_length=320),
    AfterValidator(valid_text),
    AfterValidator(relative_file),
]
Items = Annotated[list[Item], Field(max_length=8)]
Files = Annotated[list[File], Field(max_length=8)]
CommitHash = Annotated[str, StringConstraints(pattern=r"^([0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")]
ResultLimit = Annotated[int, Field(ge=1, le=50)]
ProjectLimit = Annotated[int, Field(ge=1, le=100)]
ProjectCursor = Annotated[int, Field(ge=1, le=2**63 - 1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class ProjectInput(Contract):
    project: Slug


class SaveMemory(ProjectInput):
    agent: ShortText
    category: Category
    title: ShortText
    content: Body
    request_id: ShortText | None = None


class SaveCheckpoint(ProjectInput):
    agent: ShortText
    summary: Summary
    completed: Items
    pending: Items
    blockers: Items
    branch: ShortText | None = None
    commit_hash: CommitHash | None = None
    modified_files: Files
    next_steps: Items
    dirty_worktree: bool
    request_id: ShortText | None = None


class ContextInput(ProjectInput):
    limit: ResultLimit | None = None


class SearchInput(ProjectInput):
    query: ShortText
    mode: Literal["text", "hybrid"] = "text"
    category: Category | None = None
    limit: ResultLimit = 20


class ListProjectsInput(Contract):
    limit: ProjectLimit = 50
    cursor: ProjectCursor | None = None


class Memory(SaveMemory):
    id: int
    created_at: str


class Checkpoint(SaveCheckpoint):
    id: int
    created_at: str


class Project(Contract):
    id: int
    slug: Slug
    name: str
    created_at: str


class SearchResult(Contract):
    memories: list[Memory]
    has_more: bool


class LatestCheckpoint(Contract):
    checkpoint: Checkpoint | None


class ContextResult(SearchResult):
    project: Slug
    project_metadata: Project | None
    latest_checkpoint: Checkpoint | None
    limit: int
    count: int
    truncated_by_budget: bool
    character_budget: int


class ProjectPage(Contract):
    projects: list[Project]
    next_cursor: ProjectCursor | None


class HybridResult(SearchResult):
    mode: Literal["text", "hybrid"]
    truncated_by_budget: bool = False


class SummaryInput(ProjectInput):
    limit: Annotated[int, Field(ge=1, le=10)] = 5


class SummarySource(Contract):
    memory_id: int
    title: str
    excerpt: str


class DerivedSummary(Contract):
    derived: Literal[True] = True
    method: Literal["extractive"] = "extractive"
    sources: list[SummarySource]
