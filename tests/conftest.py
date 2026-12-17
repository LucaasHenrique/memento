from pathlib import Path

import pytest

from memento.database import Database
from memento.services.memory import MemoryService


@pytest.fixture
def service(tmp_path: Path) -> MemoryService:
    database = Database(tmp_path / "memory.db")
    database.initialize()
    return MemoryService(database)
