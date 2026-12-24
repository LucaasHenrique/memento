import logging

import uvicorn
from mcp.server.auth.provider import ProviderTokenVerifier
from starlette.types import ASGIApp

from memento.config import ConfigurationError, Settings
from memento.dashboard import dashboard_routes
from memento.database import Database, StorageError
from memento.device_oauth import DeviceOAuth
from memento.device_pages import DevicePages
from memento.device_store import DeviceStore
from memento.http_guard import SecureHttpGuard
from memento.identity import LocalJwksVerifier
from memento.postgres import PostgresDatabase
from memento.semantic import LocalEmbedder, SemanticIndex
from memento.server import MAX_REQUEST_BYTES, build_server, transport_security
from memento.services.access import AccessService
from memento.services.memory import MemoryService


def build_http_app(settings: Settings, database: Database) -> ASGIApp:
    semantic = (
        SemanticIndex(database, LocalEmbedder(settings.model_dir)) if settings.model_dir else None
    )
    auth = None
    routes = None
    verifier = None
    access = None
    secure = settings.https
    if secure is not None:
        assert isinstance(database, PostgresDatabase)
        access = AccessService(database, allow_all_projects=settings.public is not None)
    if settings.public is not None:
        assert isinstance(database, PostgresDatabase)
        store = DeviceStore(database, settings.public.origin + "/")
        provider = DeviceOAuth(settings.public, store)
        auth = provider.auth_settings()
        verifier = ProviderTokenVerifier(provider)
        routes = provider.oauth_routes() + DevicePages(settings.public, store).routes()
    elif settings.security is not None:
        assert access is not None
        verifier = LocalJwksVerifier(settings.security)
        auth = verifier.auth_settings()
        routes = dashboard_routes(access)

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
        auth=auth,
        token_verifier=verifier,
        custom_starlette_routes=routes,
    )
    # O SDK inclui Host e Origin rejeitados nas mensagens de diagnóstico.
    logging.getLogger("mcp.server.transport_security").setLevel(logging.ERROR)
    return SecureHttpGuard(app, secure, max_body_bytes=MAX_REQUEST_BYTES) if secure else app


def main() -> int:
    try:
        settings = Settings.from_env()
        database = (
            PostgresDatabase(settings.postgres_dsn, password=settings.postgres_password)
            if settings.postgres_dsn
            else Database(settings.db_path)
        )
        database.initialize()
        http = build_http_app(settings, database)
    except (ConfigurationError, StorageError) as exc:
        logging.error("%s", exc)
        return 1

    secure = settings.https
    uvicorn.run(
        http,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        access_log=False,
        proxy_headers=False,
        limit_concurrency=64 if secure else None,
        timeout_keep_alive=5,
        ssl_certfile=str(secure.tls_certificate) if secure else None,
        ssl_keyfile=str(secure.tls_key) if secure else None,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
