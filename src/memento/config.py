import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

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
        )
