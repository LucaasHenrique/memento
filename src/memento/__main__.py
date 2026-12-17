import logging

import uvicorn

from memento.config import ConfigurationError, Settings
from memento.database import Database, StorageError
from memento.postgres import PostgresDatabase
from memento.semantic import LocalEmbedder, SemanticIndex
from memento.server import MAX_REQUEST_BYTES, build_server, transport_security
from memento.services.memory import MemoryService


def main() -> int:
    try:
        settings = Settings.from_env()
        database = (
            PostgresDatabase(settings.postgres_dsn, password=settings.postgres_password)
            if settings.postgres_dsn
            else Database(settings.db_path)
        )
        database.initialize()
    except (ConfigurationError, StorageError) as exc:
        logging.error("%s", exc)
        return 1

    semantic = (
        SemanticIndex(database, LocalEmbedder(settings.model_dir)) if settings.model_dir else None
    )
    server = build_server(
        MemoryService(database, default_context=settings.max_context, semantic=semantic)
    )
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        host=settings.host,
        transport_security=transport_security(settings),
        max_request_body_size=MAX_REQUEST_BYTES,
    )
    # O SDK inclui Host e Origin rejeitados nas mensagens de diagnóstico.
    logging.getLogger("mcp.server.transport_security").setLevel(logging.ERROR)
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
