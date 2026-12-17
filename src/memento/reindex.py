"""Preenche embeddings ausentes de um projeto, retomando a partir do estado do banco."""

import argparse

from memento.config import Settings
from memento.models import ProjectInput
from memento.postgres import PostgresDatabase
from memento.semantic import LocalEmbedder, SemanticIndex


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    args = parser.parse_args()
    settings = Settings.from_env()
    if settings.postgres_dsn is None or settings.model_dir is None:
        parser.error("Configure o PostgreSQL e o modelo local antes de indexar.")
    project = ProjectInput(project=args.project).project
    database = PostgresDatabase(settings.postgres_dsn, password=settings.postgres_password)
    database.initialize()
    indexed, failed = SemanticIndex(database, LocalEmbedder(settings.model_dir)).reindex(project)
    print(f"Indexados: {indexed}. Falhas: {failed}.")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
