"""Importa um snapshot SQLite em um esquema PostgreSQL recém-inicializado."""

import argparse
import os
import shutil
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from memento.config import ConfigurationError, memento_environment, postgres_password_from_env
from memento.database import StorageError
from memento.postgres import PostgresDatabase

TABLES = ("projects", "memories", "checkpoints")


def import_sqlite(source: Path, target: PostgresDatabase) -> dict[str, int]:
    if not source.is_file():
        raise StorageError("Informe um snapshot SQLite existente.")
    counts = {}
    try:
        with (
            closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as origin,
            target.connection(write=True) as destination,
        ):
            origin.execute("BEGIN")
            if origin.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise StorageError("O importador aceita snapshots SQLite do MVP (versão 1).")
            destination.execute("LOCK TABLE projects, memories, checkpoints IN EXCLUSIVE MODE")
            for table in TABLES:
                # Os identificadores provêm exclusivamente do catálogo acima.
                if destination.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None:
                    raise StorageError("A importação requer um PostgreSQL vazio.")
            for table in TABLES:
                rows = origin.execute(f"SELECT * FROM {table} ORDER BY id")
                count = 0
                last_id = 0
                for row in rows:
                    marks = ", ".join("?" for _ in row)
                    destination.execute(f"INSERT INTO {table} VALUES ({marks})", tuple(row))
                    count += 1
                    last_id = row[0]
                if count:
                    destination.execute(
                        f"ALTER TABLE {table} ALTER COLUMN id RESTART WITH {last_id + 1}"
                    )
                counts[table] = count
    except sqlite3.Error:
        raise StorageError("Falha ao ler o snapshot SQLite.") from None
    return counts


@contextmanager
def snapshot_path(source: str) -> Iterator[Path]:
    if source != "-":
        yield Path(source)
        return
    with TemporaryDirectory(prefix="memento-import-") as directory:
        snapshot = Path(directory) / "snapshot.db"
        with snapshot.open("wb") as destination:
            shutil.copyfileobj(sys.stdin.buffer, destination)
        yield snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sqlite", help="SQLite snapshot path, or - to read standard input.")
    args = parser.parse_args()
    env = memento_environment(os.environ)
    dsn = env.get("MEMENTO_POSTGRES_DSN")
    if not dsn:
        parser.error("Defina MEMENTO_POSTGRES_DSN para o destino.")
    try:
        target = PostgresDatabase(dsn, password=postgres_password_from_env(env))
        with snapshot_path(args.sqlite) as source:
            target.initialize()
            counts = import_sqlite(source, target)
    except (ConfigurationError, StorageError) as exc:
        parser.exit(1, f"{exc}\n")
    except OSError:
        parser.exit(1, "Could not read or stage the SQLite snapshot.\n")
    print(counts)


if __name__ == "__main__":
    main()
