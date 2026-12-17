import pytest
from pydantic import ValidationError

from agent_memory.models import ContextInput, ListProjectsInput, SaveMemory, SearchInput
from agent_memory.services.memory import CONTEXT_CHARACTER_BUDGET, MemoryService


def memory(project: str = "one", **overrides: str) -> SaveMemory:
    payload = dict(project=project, agent="cli", category="decision", title="Ação", content="Olá")
    return SaveMemory.model_validate(payload | overrides)


def test_context_isolation_and_pagination(service: MemoryService) -> None:
    empty = service.get_context(ContextInput(project="missing"))
    assert empty.memories == []
    assert empty.latest_checkpoint is None
    assert empty.project_metadata is None
    assert service.list_projects(ListProjectsInput()).projects == []

    first = service.save_memory(memory(request_id="request"))
    assert service.save_memory(memory(request_id="request")) == first
    second = service.save_memory(memory(content="Café"))
    third = service.save_memory(memory("two", request_id="request"))
    assert first.id != third.id
    context = service.get_context(ContextInput(project="one", limit=1))
    assert context.memories == [second]
    assert context.count == 1 and context.has_more and not context.truncated_by_budget
    assert context.project_metadata.name == "one"
    assert service.get_context(ContextInput(project="two")).memories == [third]

    page = service.list_projects(ListProjectsInput(limit=1))
    assert [item.slug for item in page.projects] == ["one"]
    assert page.next_cursor == page.projects[0].id
    second_page = service.list_projects(ListProjectsInput(limit=1, cursor=page.next_cursor))
    assert [item.slug for item in second_page.projects] == ["two"]
    assert second_page.next_cursor is None


def test_literal_search(service: MemoryService) -> None:
    record = service.save_memory(memory(content="Unicode café; a%_!b"))
    service.save_memory(memory("two", content="a%_!b"))
    service.save_memory(memory(category="note", content="a%_!b"))
    assert service.search_memory(
        SearchInput(project="one", query="a%_!", category="decision")
    ).memories == [record]
    assert service.search_memory(SearchInput(project="one", query="café")).memories == [record]
    assert service.search_memory(SearchInput(project="one", query="Aç")).memories
    assert service.search_memory(SearchInput(project="one", query="%_!", limit=1)).has_more
    assert service.search_memory(SearchInput(project="one", query="' OR 1=1 --")).memories == []
    assert service.search_memory(SearchInput(project="none", query="%")).memories == []


def test_context_budget_covers_serialized_json(service: MemoryService) -> None:
    for i in range(4):
        service.save_memory(memory(title=str(i), content='"' * 10_000))
    context = service.get_context(ContextInput(project="one"))
    assert len(context.model_dump_json()) <= CONTEXT_CHARACTER_BUDGET
    assert context.count == 1
    assert context.truncated_by_budget and context.has_more
    assert context.memories[0].title == "3"


@pytest.mark.parametrize(
    "overrides",
    [
        {"project": ""},
        {"project": "a/b"},
        {"agent": " "},
        {"title": ""},
        {"category": "unknown"},
        {"content": "x" * 10_001},
        {"content": " "},
        {"content": "bad\x00"},
        {"content": "bad\ud800"},
        {"request_id": ""},
    ],
)
def test_memory_validation(overrides: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        memory(**overrides)


def test_limit_validation() -> None:
    with pytest.raises(ValidationError):
        ContextInput(project="one", limit=51)
    with pytest.raises(ValidationError):
        SearchInput(project="one", query="x", limit=0)
    with pytest.raises(ValidationError):
        SearchInput(project="one", query=" ")
    with pytest.raises(ValidationError):
        ListProjectsInput(limit=101)
    with pytest.raises(ValidationError):
        ListProjectsInput(cursor=2**63)
