"""Gera uma cópia consistente de um banco SQLite, mesmo com WAL ativo."""

import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


class BackupError(RuntimeError):
    """Falha segura para exibir no terminal."""


def backup(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise BackupError("O banco de origem precisa existir.")
    if destination.exists() or destination.is_symlink():
        raise BackupError("O destino já existe. Informe um novo arquivo.")

    try:
        with TemporaryDirectory(prefix=".agent-memory-backup-", dir=destination.parent) as temp:
            snapshot = Path(temp) / "snapshot.db"
            with open(snapshot, "xb", opener=_private_open):
                pass
            uri = f"{source.resolve().as_uri()}?mode=ro"
            with (
                closing(sqlite3.connect(uri, uri=True, timeout=5)) as origin,
                closing(sqlite3.connect(snapshot, timeout=5)) as target,
            ):
                origin.backup(target, pages=128)
                mode = target.execute("PRAGMA journal_mode = DELETE").fetchone()[0]
                check = target.execute("PRAGMA quick_check").fetchall()
                if mode != "delete" or check != [("ok",)]:
                    raise BackupError("A cópia não passou na verificação de integridade.")
            # O link publica a cópia de uma vez e falha se outro processo ocupou o nome.
            os.link(snapshot, destination)
    except FileExistsError:
        raise BackupError("O destino já existe. Informe um novo arquivo.") from None
    except (OSError, sqlite3.Error):
        raise BackupError(
            "Falha ao criar o backup SQLite. Verifique os arquivos e permissões."
        ) from None


def _private_open(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        backup(args.source, args.destination)
    except BackupError as exc:
        parser.exit(1, f"{exc}\n")
    print("Backup SQLite criado e verificado.")


if __name__ == "__main__":
    main()
