import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from typing import Literal
from urllib.parse import SplitResult, urlsplit

LogLevel = Literal["CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"]


class ConfigurationError(ValueError):
    """Configuração inválida, sem incluir o valor fornecido."""


def _integer(name: str, value: str, maximum: int) -> int:
    try:
        result = int(value)
    except ValueError:
        raise ConfigurationError(f"{name} deve ser um inteiro entre 1 e {maximum}.") from None
    if not 1 <= result <= maximum:
        raise ConfigurationError(f"{name} deve estar entre 1 e {maximum}.")
    return result


def memento_environment(env: Mapping[str, str]) -> dict[str, str]:
    """Prefer Memento settings while accepting names used by earlier deployments."""
    legacy_prefix = "AGENT_MEMORY_"
    return {
        **{
            "MEMENTO_" + key.removeprefix(legacy_prefix): value
            for key, value in env.items()
            if key.startswith(legacy_prefix)
        },
        **env,
    }


def postgres_password_from_env(env: Mapping[str, str]) -> str | None:
    path = env.get("MEMENTO_POSTGRES_PASSWORD_FILE")
    if path is None:
        return None
    if not env.get("MEMENTO_POSTGRES_DSN"):
        raise ConfigurationError("MEMENTO_POSTGRES_PASSWORD_FILE requires a PostgreSQL DSN.")
    try:
        password = Path(path).read_text(encoding="utf-8").removesuffix("\n")
    except (OSError, UnicodeError, ValueError):
        raise ConfigurationError("Cannot read the PostgreSQL password file.") from None
    if not password or any(char in password for char in ("\n", "\x00")):
        raise ConfigurationError("The PostgreSQL password file must contain one nonempty line.")
    return password


def _https_url(value: str) -> SplitResult:
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ConfigurationError("OAuth URLs must be valid HTTPS URLs.") from None
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or port == 0
        or not value.isascii()
        or url.netloc != url.netloc.lower()
        or any(char.isspace() for char in value)
    ):
        raise ConfigurationError("OAuth URLs must be canonical HTTPS URLs.")
    return url


@dataclass(frozen=True, slots=True)
class SecureSettings:
    issuer: str
    resource: str
    jwks_path: Path
    tls_certificate: Path
    tls_key: Path
    requests_per_minute: int = 120

    @property
    def authority(self) -> str:
        return urlsplit(self.resource).netloc

    @classmethod
    def from_env(cls, env: Mapping[str, str], dsn: str | None) -> "SecureSettings | None":
        names = (
            "MEMENTO_OAUTH_ISSUER",
            "MEMENTO_OAUTH_RESOURCE",
            "MEMENTO_OAUTH_JWKS",
            "MEMENTO_TLS_CERT",
            "MEMENTO_TLS_KEY",
        )
        if not any(name in env for name in names):
            return None
        if not dsn or not all(env.get(name) for name in names):
            raise ConfigurationError(
                "OAuth mode requires PostgreSQL, issuer, resource, JWKS and TLS."
            )
        issuer, resource, jwks, cert, key = (env[name] for name in names)
        _https_url(issuer)
        _https_url(resource)
        if urlsplit(resource).path != "/mcp":
            raise ConfigurationError("The OAuth resource URL must end in /mcp.")
        paths = tuple(Path(location) for location in (jwks, cert, key))
        if not all(path.is_file() for path in paths):
            raise ConfigurationError("OAuth JWKS and TLS files must exist.")
        limit = _integer(
            "MEMENTO_REQUESTS_PER_MINUTE",
            env.get("MEMENTO_REQUESTS_PER_MINUTE", "120"),
            10_000,
        )
        return cls(issuer, resource, *paths, limit)


@dataclass(frozen=True, slots=True)
class PublicSettings:
    resource: str
    tls_certificate: Path
    tls_key: Path
    admin_digest: str = field(repr=False)
    requests_per_minute: int = 120

    @property
    def authority(self) -> str:
        return urlsplit(self.resource).netloc

    @property
    def origin(self) -> str:
        return f"https://{self.authority}"

    @classmethod
    def from_env(cls, env: Mapping[str, str], dsn: str | None) -> "PublicSettings | None":
        names = ("MEMENTO_PUBLIC_RESOURCE", "MEMENTO_ADMIN_PASSWORD_FILE")
        if not any(name in env for name in names):
            return None
        if not dsn or not all(
            env.get(name) for name in (*names, "MEMENTO_TLS_CERT", "MEMENTO_TLS_KEY")
        ):
            raise ConfigurationError(
                "Public mode requires PostgreSQL, the public MCP URL, TLS and an admin secret."
            )
        resource = env["MEMENTO_PUBLIC_RESOURCE"]
        url = _https_url(resource)
        if url.path != "/mcp" or url.port == 443:
            raise ConfigurationError("Use the canonical public HTTPS URL ending in /mcp.")
        cert = Path(env["MEMENTO_TLS_CERT"])
        key = Path(env["MEMENTO_TLS_KEY"])
        if not cert.is_file() or not key.is_file():
            raise ConfigurationError("Public mode TLS files must exist.")
        try:
            password = Path(env["MEMENTO_ADMIN_PASSWORD_FILE"]).read_text(encoding="ascii").strip()
        except (OSError, UnicodeError, ValueError):
            raise ConfigurationError("Cannot read the public admin secret.") from None
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", password):
            raise ConfigurationError(
                "The public admin secret must be a random 32 to 128 character value."
            )
        limit = _integer(
            "MEMENTO_REQUESTS_PER_MINUTE", env.get("MEMENTO_REQUESTS_PER_MINUTE", "120"), 10_000
        )
        return cls(resource, cert, key, sha256(password.encode()).hexdigest(), limit)


TAILNET_IPV4 = IPv4Network("100.64.0.0/10")
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


@dataclass(frozen=True, slots=True)
class TailnetSettings:
    address: IPv4Address
    hostname: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "TailnetSettings | None":
        address = env.get("MEMENTO_TAILNET_IP")
        hostname = env.get("MEMENTO_TAILNET_HOSTNAME") or None
        if address is None:
            if hostname is not None:
                raise ConfigurationError("MEMENTO_TAILNET_HOSTNAME requires MEMENTO_TAILNET_IP.")
            return None
        try:
            ip = IPv4Address(address)
        except ValueError:
            raise ConfigurationError("MEMENTO_TAILNET_IP must be a tailnet IPv4 address.") from None
        if ip not in TAILNET_IPV4:
            raise ConfigurationError("MEMENTO_TAILNET_IP must be inside 100.64.0.0/10.")
        if hostname is not None and (
            len(hostname) > 253
            or not any(char.isalpha() for char in hostname)
            or not all(DNS_LABEL.fullmatch(label) for label in hostname.split("."))
        ):
            raise ConfigurationError("MEMENTO_TAILNET_HOSTNAME must be a lowercase DNS name.")
        return cls(ip, hostname)


@dataclass(frozen=True, slots=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8000
    db_path: Path = Path("./data/memory.db")
    log_level: LogLevel = "INFO"
    max_context: int = 20
    tunnel_port: int | None = None
    postgres_dsn: str | None = field(default=None, repr=False)
    model_dir: Path | None = None
    postgres_password: str | None = field(default=None, repr=False)
    security: SecureSettings | None = None
    tailnet: TailnetSettings | None = None
    public: PublicSettings | None = None

    @property
    def https(self) -> SecureSettings | PublicSettings | None:
        return self.public or self.security

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = memento_environment(os.environ if env is None else env)
        defaults = cls()
        host = env.get("MEMENTO_HOST", defaults.host)
        if host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}:
            raise ConfigurationError(
                "MEMENTO_HOST deve ser loopback ou 0.0.0.0 dentro do contêiner."
            )
        port = _integer("MEMENTO_PORT", env.get("MEMENTO_PORT", "8000"), 65535)
        db = env.get("MEMENTO_DB", str(defaults.db_path))
        if not db.strip() or "\x00" in db or db == ":memory:":
            raise ConfigurationError("MEMENTO_DB deve apontar para um arquivo SQLite.")
        level = env.get("MEMENTO_LOG_LEVEL", defaults.log_level).upper()
        if level not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ConfigurationError("MEMENTO_LOG_LEVEL inválido.")
        limit = _integer("MEMENTO_MAX_CONTEXT", env.get("MEMENTO_MAX_CONTEXT", "20"), 50)
        tunnel = env.get("MEMENTO_TUNNEL_PORT")
        tunnel_port = None if tunnel is None else _integer("MEMENTO_TUNNEL_PORT", tunnel, 65535)
        dsn = env.get("MEMENTO_POSTGRES_DSN") or None
        model = env.get("MEMENTO_MODEL_DIR")
        if model and not dsn:
            raise ConfigurationError("O modelo semântico requer PostgreSQL com pgvector.")
        public = PublicSettings.from_env(env, dsn)
        if public and any(
            name in env
            for name in ("MEMENTO_OAUTH_ISSUER", "MEMENTO_OAUTH_RESOURCE", "MEMENTO_OAUTH_JWKS")
        ):
            raise ConfigurationError("The public invite and external OAuth profiles are separate.")
        security = SecureSettings.from_env(env, dsn) if public is None else None
        tailnet = TailnetSettings.from_env(env)
        if security is not None and tailnet is not None:
            raise ConfigurationError("The tailnet HTTP and OAuth HTTPS modes are separate.")
        if public is not None and tailnet is not None:
            raise ConfigurationError("The public HTTPS and tailnet HTTP profiles are separate.")
        return cls(
            host,
            port,
            Path(db),
            level,
            limit,
            tunnel_port,
            dsn,
            Path(model) if model else None,
            postgres_password_from_env(env),
            security,
            tailnet,
            public,
        )
