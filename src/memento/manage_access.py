"""Grant or revoke a subject's access using an operator's database connection."""

import argparse

from pydantic import ValidationError

from memento.config import ConfigurationError, Settings
from memento.database import StorageError
from memento.identity import Identity, valid_identity_value
from memento.models import ProjectInput
from memento.postgres import PostgresDatabase
from memento.services.access import AccessService


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    grant = commands.add_parser("grant")
    revoke = commands.add_parser("revoke")
    for command in (grant, revoke):
        command.add_argument("project")
        command.add_argument("subject", help="Exact OAuth sub claim from the configured issuer.")
    grant.add_argument("role", choices=("reader", "writer", "admin"))
    args = parser.parse_args()
    try:
        settings = Settings.from_env()
        if settings.postgres_dsn is None or settings.security is None:
            parser.error("Configure PostgreSQL and OAuth before managing grants.")
        project = ProjectInput(project=args.project).project
        if not valid_identity_value(args.subject):
            parser.error("Invalid OAuth subject.")
        identity = Identity(settings.security.issuer, args.subject)
        database = PostgresDatabase(settings.postgres_dsn, password=settings.postgres_password)
        database.initialize()
        access = AccessService(database)
        if args.command == "grant":
            access.grant(project, identity, args.role)
        else:
            access.revoke(project, identity)
    except (ConfigurationError, StorageError, ValidationError) as exc:
        parser.exit(1, f"{exc}\n")
    print(identity.agent)


if __name__ == "__main__":
    main()
