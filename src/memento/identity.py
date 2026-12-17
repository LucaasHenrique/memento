import asyncio
import json
from dataclasses import dataclass
from hashlib import sha256

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings

from memento.config import ConfigurationError, SecureSettings

OAUTH_SCOPE = "memento"
MAX_TOKEN_LIFETIME = 900


class AccessDenied(ValueError):
    """The caller failed an authentication or authorization check."""


@dataclass(frozen=True, slots=True)
class Identity:
    issuer: str
    subject: str

    @property
    def agent(self) -> str:
        digest = sha256(f"{self.issuer}\x00{self.subject}".encode()).hexdigest()
        return f"oauth:{digest}"


def valid_identity_value(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 200
        and value == value.strip()
        and value.isprintable()
    )


def authenticated_identity() -> Identity:
    token = get_access_token()
    if token is None or token.subject is None or not token.claims:
        raise AccessDenied("Authentication is required.")
    return Identity(token.claims["iss"], token.subject)


class LocalJwksVerifier:
    def __init__(self, settings: SecureSettings) -> None:
        self.settings = settings
        try:
            auth = self.auth_settings()
            if (
                str(auth.issuer_url) != settings.issuer
                or str(auth.resource_server_url) != settings.resource
            ):
                raise ConfigurationError(
                    "OAuth issuer and resource URLs must use canonical spelling."
                )
            self._public_keys()
        except ConfigurationError:
            raise
        except (OSError, ValueError, jwt.PyJWTError, TypeError):
            raise ConfigurationError(
                "Cannot load usable public keys from the OAuth JWKS."
            ) from None

    def _public_keys(self) -> dict[str, RSAPublicKey]:
        with self.settings.jwks_path.open("rb") as file:
            payload = file.read(65_537)
        if len(payload) > 65_536:
            raise ValueError("JWKS is too large.")
        document = json.loads(payload)
        if not isinstance(document, dict) or not isinstance(document.get("keys"), list):
            raise ValueError("Expected a JWKS document.")
        keys = {}
        for candidate in document["keys"]:
            if not isinstance(candidate, dict):
                raise ValueError("Expected a JWK object.")
            if (
                candidate.get("kty") != "RSA"
                or candidate.get("alg", "RS256") != "RS256"
                or candidate.get("use", "sig") != "sig"
                or "d" in candidate
            ):
                continue
            kid = candidate.get("kid")
            if not valid_identity_value(kid) or kid in keys:
                raise ValueError("Each signing key needs a unique key ID.")
            key = jwt.PyJWK.from_dict(candidate, algorithm="RS256").key
            if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
                raise ValueError("RSA signing keys must have at least 2048 bits.")
            keys[kid] = key
        if not keys:
            raise ValueError("JWKS has no usable signing keys.")
        return keys

    def auth_settings(self) -> AuthSettings:
        return AuthSettings(
            issuer_url=self.settings.issuer,
            resource_server_url=self.settings.resource,
            required_scopes=[OAUTH_SCOPE],
            validate_token_resource=True,
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        return await asyncio.to_thread(self._verify, token)

    def _verify(self, token: str) -> AccessToken | None:
        if len(token) > 8192:
            return None
        try:
            header = jwt.get_unverified_header(token)
            token_type = header.get("typ")
            if (
                header.get("alg") != "RS256"
                or not isinstance(token_type, str)
                or token_type.lower() not in {"at+jwt", "application/at+jwt"}
            ):
                return None
            kid = header.get("kid")
            if not valid_identity_value(kid):
                return None
            key = self._public_keys().get(kid)
            if key is None:
                return None
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self.settings.issuer,
                audience=self.settings.resource,
                options={"require": ["iss", "aud", "sub", "exp", "iat", "client_id"]},
            )
            if not valid_identity_value(claims["sub"]) or not valid_identity_value(
                claims["client_id"]
            ):
                return None
            expires, issued = claims["exp"], claims["iat"]
            if type(expires) is not int or type(issued) is not int:
                return None
            if not 0 < expires - issued <= MAX_TOKEN_LIFETIME:
                return None
            scope = claims.get("scope", "")
            if not isinstance(scope, str):
                return None
            scopes = scope.split()
            if "agent-memory" in scopes and OAUTH_SCOPE not in scopes:
                scopes.append(OAUTH_SCOPE)
            return AccessToken(
                token=token,
                client_id=claims["client_id"],
                subject=claims["sub"],
                scopes=scopes,
                expires_at=expires,
                resource=self.settings.resource,
                claims={"iss": self.settings.issuer},
            )
        except (OSError, ValueError, jwt.PyJWTError, TypeError):
            return None
