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

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        defaults = cls()
        host = env.get("AGENT_MEMORY_HOST", defaults.host)
        if host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}:
            raise ConfigurationError(
                "AGENT_MEMORY_HOST deve ser loopback ou 0.0.0.0 dentro do contêiner."
            )
        port = _integer("AGENT_MEMORY_PORT", env.get("AGENT_MEMORY_PORT", "8000"), 65535)
        db = env.get("AGENT_MEMORY_DB", str(defaults.db_path))
        if not db.strip() or "\x00" in db or db == ":memory:":
            raise ConfigurationError("AGENT_MEMORY_DB deve apontar para um arquivo SQLite.")
        level = env.get("AGENT_MEMORY_LOG_LEVEL", defaults.log_level).upper()
        if level not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ConfigurationError("AGENT_MEMORY_LOG_LEVEL inválido.")
        limit = _integer("AGENT_MEMORY_MAX_CONTEXT", env.get("AGENT_MEMORY_MAX_CONTEXT", "20"), 50)
        tunnel = env.get("AGENT_MEMORY_TUNNEL_PORT")
        tunnel_port = (
            None if tunnel is None else _integer("AGENT_MEMORY_TUNNEL_PORT", tunnel, 65535)
        )
        dsn = env.get("AGENT_MEMORY_POSTGRES_DSN") or None
        model = env.get("AGENT_MEMORY_MODEL_DIR")
        if model and not dsn:
            raise ConfigurationError("O modelo semântico requer PostgreSQL com pgvector.")
        return cls(
            host, port, Path(db), level, limit, tunnel_port, dsn, Path(model) if model else None
        )
