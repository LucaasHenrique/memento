from pathlib import Path

import pytest

from agent_memory.database import Database
from agent_memory.services.memory import MemoryService


@pytest.fixture
def service(tmp_path: Path) -> MemoryService:
    database = Database(tmp_path / "memory.db")
    database.initialize()
    return MemoryService(database)
