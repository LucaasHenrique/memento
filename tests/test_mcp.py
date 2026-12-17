from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from agent_memory.config import Settings
from agent_memory.server import transport_security
from scripts.smoke_test import TOOLS, call, client, exercise, local_server, verify


async def test_http_clients_and_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "memory.db"
    with local_server(db_path) as url:
        await exercise(url, "test-project")
        async with client(url) as session:
            listing = await session.list_tools()
            assert {tool.name for tool in listing.tools} == TOOLS
            for tool in listing.tools:
                assert tool.input_schema["type"] == "object"
                assert tool.output_schema["type"] == "object"
            assert await call(session, "list_projects") == {
                "projects": [
                    (await call(session, "get_context", project="test-project"))["project_metadata"]
                ],
                "next_cursor": None,
            }

    with local_server(db_path) as url:
        await verify(url, "test-project")


async def test_tool_errors_do_not_echo_payloads_or_log_secrets(tmp_path: Path) -> None:
    secret = "private-test-marker"
    log_file = tmp_path / "server.log"
    with local_server(tmp_path / "memory.db", log_file=log_file) as url:
        async with client(url) as session:
            invalid = await session.call_tool(
                "save_memory",
                dict(project="test", agent="agent", title="test", category=secret, content=secret),
            )
            assert invalid.is_error and "category" in invalid.content[0].text
            assert secret not in invalid.model_dump_json()
            oversized = await session.call_tool(
                "save_memory",
                dict(
                    project="test",
                    agent="agent",
                    title="test",
                    category="note",
                    content="x" * 10_001,
                ),
            )
            assert oversized.is_error and "content" in oversized.content[0].text

            record = dict(
                project="test",
                agent="agent",
                title="test",
                category="note",
                content=secret,
                request_id="retry",
            )
            await call(session, "save_memory", **record)
            conflict = await session.call_tool("save_memory", record | {"title": "different"})
            assert conflict.is_error
            assert "request_id" in conflict.content[0].text
            assert secret not in conflict.model_dump_json()
    assert secret not in log_file.read_text()


def test_http_host_origin_and_request_size(tmp_path: Path) -> None:
    with local_server(tmp_path / "memory.db", host="0.0.0.0") as url:
        port = urlsplit(url).port

        def status(host: str, origin: str, body: str = "{}") -> int:
            conn = HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                conn.request(
                    "POST",
                    "/mcp",
                    body=body,
                    headers={
                        "Host": host,
                        "Origin": origin,
                        "Content-Type": "application/json",
                        "Accept": "application/json, text/event-stream",
                    },
                )
                response = conn.getresponse()
                response.read()
                return response.status
            finally:
                conn.close()

        address = f"127.0.0.1:{port}"
        assert status("external.example", f"http://{address}") == 421
        assert status(address, "http://external.example") == 403
        assert status(address, f"https://{address}") == 403
        assert status(address, f"http://{address}", " " * (129 * 1024)) == 413
        init = (
            '{"jsonrpc":"2.0","id":1,"method":"initialize","params":'
            '{"protocolVersion":"2025-11-25","capabilities":{},'
            '"clientInfo":{"name":"test","version":"1"}}}'
        )
        assert status(address, f"http://{address}", init) == 200


def test_only_configured_tunnel_port_is_allowed() -> None:
    settings = Settings.from_env({"AGENT_MEMORY_TUNNEL_PORT": "8001"})
    security = transport_security(settings)
    assert "127.0.0.1:8000" in security.allowed_hosts
    assert "127.0.0.1:8001" in security.allowed_hosts
    assert "127.0.0.1:8002" not in security.allowed_hosts
    assert "http://127.0.0.1:8001" in security.allowed_origins
