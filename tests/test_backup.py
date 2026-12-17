from pathlib import Path

import pytest

from agent_memory.database import Database
from agent_memory.models import ContextInput, SaveMemory
from agent_memory.services.memory import MemoryService
from scripts.backup import BackupError, backup


def test_backup_with_active_wal_and_restore(tmp_path: Path) -> None:
    original = tmp_path / "memory.db"
    database = Database(original)
    database.initialize()
    service = MemoryService(database)
    copy = tmp_path / "backup.db"

    with database.connection() as reader:
        reader.execute("BEGIN")
        assert reader.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0
        memory = service.save_memory(
            SaveMemory(project="test", agent="cli", category="note", title="Backup", content="Olá")
        )
        wal = original.with_name(f"{original.name}-wal")
        assert wal.stat().st_size > 0
        backup(original, copy)
        assert reader.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0

    previous = original.rename(tmp_path / "previous.db")
    backup(copy, original)
    restored = Database(original)
    restored.initialize()
    assert MemoryService(restored).get_context(ContextInput(project="test")).memories == [memory]
    assert previous.exists()
    assert copy.stat().st_mode & 0o777 == 0o600


def test_backup_refuses_missing_source_corrupt_source_and_existing_destination(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.db"
    destination = tmp_path / "destination.db"
    with pytest.raises(BackupError, match="origem"):
        backup(source, destination)
    source.write_text("invalid database file")
    with pytest.raises(BackupError, match="Falha ao criar"):
        backup(source, destination)
    assert not destination.exists()
    Database(source := tmp_path / "valid.db").initialize()
    destination.write_text("preserved")
    with pytest.raises(BackupError, match="já existe"):
        backup(source, destination)
    assert destination.read_text() == "preserved"
