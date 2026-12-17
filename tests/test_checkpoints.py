from typing import Any

import pytest
from pydantic import ValidationError

from agent_memory.database import RequestConflict
from agent_memory.models import ContextInput, ProjectInput, SaveCheckpoint, SaveMemory
from agent_memory.services.memory import CONTEXT_CHARACTER_BUDGET, MemoryService


def checkpoint(**overrides: Any) -> SaveCheckpoint:
    payload = dict(
        project="one",
        agent="notebook",
        summary="Marco de integração",
        completed=["Gravação"],
        pending=["Validação"],
        blockers=[],
        branch="feat/mcp",
        commit_hash="f" * 40,
        modified_files=["src/ação.py"],
        next_steps=["Execute os testes"],
        dirty_worktree=True,
        request_id="checkpoint-1",
    )
    return SaveCheckpoint.model_validate(payload | overrides)


def test_checkpoints(service: MemoryService) -> None:
    assert service.get_latest_checkpoint(ProjectInput(project="one")).checkpoint is None
    original = service.save_checkpoint(checkpoint())
    assert service.save_checkpoint(checkpoint()) == original
    with pytest.raises(RequestConflict):
        service.save_checkpoint(checkpoint(dirty_worktree=False))

    second = service.save_checkpoint(
        checkpoint(request_id=None, dirty_worktree=False, commit_hash=None)
    )
    assert original.completed == ["Gravação"]
    assert original.pending == ["Validação"]
    assert original.blockers == []
    assert original.branch == "feat/mcp"
    assert original.commit_hash == "f" * 40 and original.dirty_worktree
    assert original.modified_files == ["src/ação.py"]
    assert original.next_steps == ["Execute os testes"]
    assert second.id > original.id and not second.dirty_worktree
    assert service.get_latest_checkpoint(ProjectInput(project="one")).checkpoint == second
    assert service.get_latest_checkpoint(ProjectInput(project="two")).checkpoint is None
    assert service.get_context(ContextInput(project="one")).latest_checkpoint == second


@pytest.mark.parametrize(
    "overrides",
    [
        {"completed": [" "]},
        {"pending": ["x"] * 9},
        {"blockers": ["x" * 241]},
        {"modified_files": ["../escape"]},
        {"modified_files": ["/absolute"]},
        {"modified_files": ["C:/absolute"]},
        {"modified_files": ["a\\b"]},
        {"modified_files": ["."]},
        {"modified_files": ["   "]},
        {"commit_hash": "bad"},
        {"dirty_worktree": 1},
    ],
)
def test_checkpoint_validation(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        checkpoint(**overrides)


def test_context_keeps_large_checkpoint_within_budget(service: MemoryService) -> None:

    escaped_item = '"' * 240
    record = service.save_checkpoint(
        checkpoint(
            summary='"' * 1000,
            completed=[escaped_item] * 8,
            pending=[escaped_item] * 8,
            blockers=[escaped_item] * 8,
            modified_files=['"' * 320] * 8,
            next_steps=[escaped_item] * 8,
        )
    )
    service.save_memory(
        SaveMemory(project="one", agent="a", category="note", title="a", content='"' * 10_000)
    )
    result = service.get_context(ContextInput(project="one"))
    assert result.latest_checkpoint == record
    assert len(result.model_dump_json()) <= CONTEXT_CHARACTER_BUDGET
    assert result.truncated_by_budget and result.has_more
