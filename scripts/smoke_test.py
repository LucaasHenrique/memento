"""Verifica a memória via HTTP usando dois clientes oficiais MCP."""

import argparse
import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

TOOLS = {
    "save_memory",
    "get_context",
    "search_memory",
    "save_checkpoint",
    "get_latest_checkpoint",
    "list_projects",
}


@asynccontextmanager
async def client(url: str) -> AsyncIterator[ClientSession]:
    async with streamable_http_client(url) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=10) as session:
            await session.initialize()
            yield session


async def call(session: ClientSession, name: str, **arguments: Any) -> dict[str, Any]:
    result = await session.call_tool(name, arguments)
    if result.is_error or result.structured_content is None:
        raise RuntimeError(f"Resultado inesperado em {name}.")
    return result.structured_content


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


@contextmanager
def local_server(
    db_path: Path,
    *,
    log_file: Path | None = None,
    host: str = "127.0.0.1",
    environment: Mapping[str, str] | None = None,
    port: int | None = None,
) -> Iterator[str]:
    if port is None:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]

    allowed_environment = ("PATH", "SYSTEMROOT", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in allowed_environment if key in os.environ}
    env.update(
        MEMENTO_HOST=host,
        MEMENTO_PORT=str(port),
        MEMENTO_DB=str(db_path),
        MEMENTO_LOG_LEVEL="DEBUG" if log_file else "WARNING",
    )
    if environment:
        env.update(environment)
    with log_file.open("wb") if log_file else open(os.devnull, "wb") as output:
        with subprocess.Popen(
            [sys.executable, "-m", "memento"],
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        ) as process:
            try:
                for _ in range(100):
                    if process.poll() is not None:
                        raise RuntimeError("O servidor MCP de teste encerrou durante o startup.")
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                            break
                    except OSError:
                        time.sleep(0.05)
                else:
                    raise RuntimeError("O servidor MCP de teste não abriu a porta.")
                scheme = "https" if "MEMENTO_TLS_CERT" in env else "http"
                yield f"{scheme}://127.0.0.1:{port}/mcp"
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


async def exercise(url: str, project: str) -> None:
    async with client(url) as first, client(url) as second:
        tools = await first.list_tools()
        require(TOOLS <= {tool.name for tool in tools.tools}, "Lista de ferramentas inesperada.")
        memory = await call(
            first,
            "save_memory",
            project=project,
            agent="smoke-notebook",
            category="decision",
            title="Critério do teste",
            content="Preservar o checkpoint entre clientes.",
            request_id="smoke-memory",
        )
        found = await call(second, "search_memory", project=project, query="checkpoint")
        require(found["memories"] == [memory], "Memória indisponível no segundo cliente.")
        first_checkpoint = await call(
            first,
            "save_checkpoint",
            project=project,
            agent="smoke-notebook",
            summary="Primeiro marco",
            completed=["Gravar decisão"],
            pending=["Confirmar a leitura"],
            blockers=[],
            branch="smoke",
            commit_hash="0" * 40,
            modified_files=[],
            next_steps=["Confirmar o checkpoint na VM"],
            dirty_worktree=False,
            request_id="smoke-checkpoint-notebook",
        )
        latest = await call(second, "get_latest_checkpoint", project=project)
        require(latest["checkpoint"] == first_checkpoint, "Checkpoint indisponível na VM simulada.")
        last = await call(
            second,
            "save_checkpoint",
            project=project,
            agent="smoke-vm",
            summary="Leitura confirmada",
            completed=["Validar checkpoint"],
            pending=[],
            blockers=[],
            branch="smoke",
            modified_files=["README.md"],
            next_steps=["Repetir após reinício"],
            dirty_worktree=True,
            request_id="smoke-checkpoint-vm",
        )
        context = await call(first, "get_context", project=project)
        require(
            context["latest_checkpoint"] == last, "Checkpoint indisponível no notebook simulado."
        )
        isolated = await call(first, "get_context", project=f"{project}-other")
        require(
            not isolated["memories"] and isolated["latest_checkpoint"] is None,
            "Falha de isolamento entre projetos.",
        )


async def verify(url: str, project: str) -> None:
    async with client(url) as session:
        context = await call(session, "get_context", project=project)
        checkpoint = context["latest_checkpoint"]
        require(
            bool(context["memories"])
            and checkpoint is not None
            and checkpoint["agent"] == "smoke-vm",
            "Memória ou checkpoint do smoke test ausente.",
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url", help="Endpoint de teste; por padrão, inicia um servidor temporário."
    )
    parser.add_argument(
        "--verify-project", help="Somente lê o projeto gerado por um smoke anterior."
    )
    args = parser.parse_args()
    if args.verify_project and not args.url:
        parser.error("--verify-project exige --url")
    project = args.verify_project or f"smoke-{uuid4().hex}"
    if args.url:
        operation = verify if args.verify_project else exercise
        asyncio.run(operation(args.url, project))
    else:
        with tempfile.TemporaryDirectory(prefix="memento-smoke-") as directory:
            db_path = Path(directory) / "memory.db"
            with local_server(db_path) as url:
                asyncio.run(exercise(url, project))
            with local_server(db_path) as url:
                asyncio.run(verify(url, project))
    print(f"Smoke test aprovado. Projeto: {project}")


if __name__ == "__main__":
    main()
