import re
from urllib.parse import urlencode

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.server.auth.routes import build_metadata, cors_middleware, create_auth_routes
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyHttpUrl
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from memento.config import PublicSettings
from memento.device_store import ACCESS_SECONDS, DeviceStore
from memento.identity import OAUTH_SCOPE

SCOPES = [OAUTH_SCOPE]
S256_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")


class DeviceOAuth(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    def __init__(self, settings: PublicSettings, store: DeviceStore) -> None:
        self.settings = settings
        self.store = store
        self.issuer = AnyHttpUrl(settings.origin)

    def auth_settings(self) -> AuthSettings:
        return AuthSettings(
            issuer_url=self.issuer,
            resource_server_url=AnyHttpUrl(self.settings.resource),
            required_scopes=SCOPES,
            validate_token_resource=True,
        )

    def oauth_routes(self) -> list[Route]:
        registration = ClientRegistrationOptions(
            enabled=True, valid_scopes=SCOPES, default_scopes=SCOPES
        )
        revocation = RevocationOptions(enabled=True)
        routes = create_auth_routes(
            self,
            self.issuer,
            client_registration_options=registration,
            revocation_options=revocation,
        )
        metadata = build_metadata(self.issuer, None, registration, revocation)
        advertised = metadata.model_dump(mode="json", by_alias=True, exclude_none=True)
        advertised.update(
            token_endpoint_auth_methods_supported=["none"],
            revocation_endpoint_auth_methods_supported=["none"],
            authorization_response_iss_parameter_supported=True,
        )

        async def discovery(request: Request) -> JSONResponse:
            return JSONResponse(advertised)

        path = "/.well-known/oauth-authorization-server"
        return [
            Route(path, cors_middleware(discovery, ["GET", "OPTIONS"]), methods=["GET", "OPTIONS"]),
            *(route for route in routes if route.path != path),
        ]

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        row = await run_in_threadpool(self.store.get_client, client_id)
        return OAuthClientInformationFull.model_validate(row) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        name = client_info.client_name or "MCP client"
        if (
            client_info.token_endpoint_auth_method != "none"
            or not client_info.client_id
            or set(client_info.grant_types) - {"authorization_code", "refresh_token"}
            or set(client_info.response_types) != {"code"}
            or len(name) > 100
            or not name.isprintable()
        ):
            raise RegistrationError("invalid_client_metadata", "Use a native public MCP client.")
        redirects = client_info.redirect_uris or []
        if not 1 <= len(redirects) <= 3 or any(
            uri.scheme != "http"
            or uri.host not in {"127.0.0.1", "localhost", "[::1]"}
            or uri.username is not None
            or uri.password is not None
            or uri.query is not None
            or uri.fragment is not None
            or len(str(uri)) > 512
            for uri in redirects
        ):
            raise RegistrationError("invalid_redirect_uri", "Use a local HTTP callback.")
        metadata = client_info.model_dump(
            mode="json",
            include={
                "client_id",
                "client_name",
                "redirect_uris",
                "grant_types",
                "response_types",
                "token_endpoint_auth_method",
                "scope",
            },
        )
        metadata["client_name"] = name
        if not await run_in_threadpool(self.store.register_client, client_info.client_id, metadata):
            raise RegistrationError("invalid_client_metadata", "Registration capacity reached.")

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource not in (None, self.settings.resource):
            raise AuthorizeError("invalid_target", "Use the configured MCP resource URL.")
        if set(params.scopes or SCOPES) != set(SCOPES):
            raise AuthorizeError("invalid_scope", "Use the memento scope.")
        if not S256_CHALLENGE.fullmatch(params.code_challenge) or len(params.state or "") > 512:
            raise AuthorizeError("invalid_request", "A valid S256 PKCE challenge is required.")
        assert client.client_id is not None
        handle = await run_in_threadpool(
            self.store.create_login, client.client_id, params.model_dump(mode="json")
        )
        if handle is None:
            raise AuthorizeError("invalid_request", "Start client registration again.")
        return self.settings.origin + "/enroll?" + urlencode({"request": handle})

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        row = await run_in_threadpool(self.store.credential, authorization_code, "code")
        if row is None or row["client_id"] != client.client_id or row["used_at"] is not None:
            return None
        params = AuthorizationParams.model_validate(row["metadata"])
        return AuthorizationCode(
            code=authorization_code,
            expires_at=row["expires_at"].timestamp(),
            client_id=row["client_id"],
            scopes=SCOPES,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=self.settings.resource,
            subject=row["installation_id"],
        )

    async def _exchange(self, token: str, kind: str, client_id: str | None) -> OAuthToken:
        assert client_id is not None
        pair = await run_in_threadpool(self.store.exchange, token, kind, client_id)
        if pair is None:
            raise TokenError("invalid_grant", "This credential is expired, used, or revoked.")
        access, refresh = pair
        return OAuthToken(
            access_token=access,
            refresh_token=refresh,
            expires_in=ACCESS_SECONDS,
            scope=OAUTH_SCOPE,
            token_type="Bearer",
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        return await self._exchange(authorization_code.code, "code", client.client_id)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        row = await run_in_threadpool(self.store.credential, refresh_token, "refresh")
        if row is None or row["client_id"] != client.client_id:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=row["client_id"],
            scopes=SCOPES,
            expires_at=int(row["expires_at"].timestamp()),
            resource=self.settings.resource,
            subject=row["installation_id"],
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        if set(scopes) != set(SCOPES):
            raise TokenError("invalid_scope", "Use the memento scope.")
        return await self._exchange(refresh_token.token, "refresh", client.client_id)

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = await run_in_threadpool(self.store.credential, token, "access")
        if row is None:
            return None
        return AccessToken(
            token=token,
            client_id=row["client_id"],
            scopes=SCOPES,
            expires_at=int(row["expires_at"].timestamp()),
            resource=self.settings.resource,
            subject=row["installation_id"],
            claims={"iss": self.store.issuer},
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        if token.subject:
            await run_in_threadpool(
                self.store.revoke_installation, token.subject, actor="oauth-client"
            )
