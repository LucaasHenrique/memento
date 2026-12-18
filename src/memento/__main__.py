import logging

import uvicorn

from memento.config import ConfigurationError, Settings
from memento.dashboard import dashboard_routes
from memento.database import Database, StorageError
from memento.http_guard import SecureHttpGuard
from memento.identity import LocalJwksVerifier
from memento.postgres import PostgresDatabase
from memento.semantic import LocalEmbedder, SemanticIndex
from memento.server import MAX_REQUEST_BYTES, build_server, transport_security
from memento.services.access import AccessService
from memento.services.memory import MemoryService


def main() -> int:
    try:
        settings = Settings.from_env()
        database = (
            PostgresDatabase(settings.postgres_dsn, password=settings.postgres_password)
            if settings.postgres_dsn
            else Database(settings.db_path)
        )
        verifier = LocalJwksVerifier(settings.security) if settings.security else None
        database.initialize()
    except (ConfigurationError, StorageError) as exc:
        logging.error("%s", exc)
        return 1

    semantic = (
        SemanticIndex(database, LocalEmbedder(settings.model_dir)) if settings.model_dir else None
    )
    access = None
    if verifier is not None:
        assert isinstance(database, PostgresDatabase)
        access = AccessService(database)
    server = build_server(
        MemoryService(database, default_context=settings.max_context, semantic=semantic),
        access=access,
    )
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        host=settings.host,
        transport_security=transport_security(settings),
        max_request_body_size=MAX_REQUEST_BYTES,
        auth=verifier.auth_settings() if verifier else None,
        token_verifier=verifier,
        custom_starlette_routes=dashboard_routes(access) if access else None,
    )
    # O SDK inclui Host e Origin rejeitados nas mensagens de diagnóstico.
    logging.getLogger("mcp.server.transport_security").setLevel(logging.ERROR)
    http = (
        SecureHttpGuard(app, settings.security, max_body_bytes=MAX_REQUEST_BYTES)
        if settings.security
        else app
    )
    uvicorn.run(
        http,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        access_log=False,
        proxy_headers=False,
        limit_concurrency=64 if settings.security else None,
        timeout_keep_alive=5,
        ssl_certfile=str(settings.security.tls_certificate) if settings.security else None,
        ssl_keyfile=str(settings.security.tls_key) if settings.security else None,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
