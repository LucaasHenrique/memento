"""Preenche embeddings ausentes de um projeto, retomando a partir do estado do banco."""

import argparse

from agent_memory.config import Settings
from agent_memory.models import ProjectInput
from agent_memory.postgres import PostgresDatabase
from agent_memory.semantic import LocalEmbedder, SemanticIndex


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    args = parser.parse_args()
    settings = Settings.from_env()
    if settings.postgres_dsn is None or settings.model_dir is None:
        parser.error("Configure o PostgreSQL e o modelo local antes de indexar.")
    project = ProjectInput(project=args.project).project
    database = PostgresDatabase(settings.postgres_dsn)
    database.initialize()
    indexed, failed = SemanticIndex(database, LocalEmbedder(settings.model_dir)).reindex(project)
    print(f"Indexados: {indexed}. Falhas: {failed}.")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
