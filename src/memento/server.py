import asyncio
from collections.abc import Callable
from typing import Any

from mcp import types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import TypeAdapter, ValidationError

from memento import collaboration_models as collaboration
from memento.config import Settings
from memento.database import RequestConflict, StorageError
from memento.models import (
    Checkpoint,
    ContextInput,
    ContextResult,
    Contract,
    DerivedSummary,
    HybridResult,
    LatestCheckpoint,
    ListProjectsInput,
    Memory,
    ProjectInput,
    ProjectPage,
    SaveCheckpoint,
    SaveMemory,
    SearchInput,
    SearchResult,
    SummaryInput,
)
from memento.postgres import PostgresDatabase
from memento.services.collaboration import CollaborationError, CollaborationService
from memento.services.memory import MemoryService

MAX_REQUEST_BYTES = 128 * 1024


def transport_security(settings: Settings) -> TransportSecuritySettings:
    ports = {settings.port}
    if settings.tunnel_port is not None:
        ports.add(settings.tunnel_port)
    hosts = []
    for host in ("127.0.0.1", "localhost", "[::1]"):
        hosts.extend(f"{host}:{port}" for port in sorted(ports))
        if 80 in ports:
            hosts.append(host)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=[f"http://{host}" for host in hosts],
    )


def build_server(service: MemoryService) -> Server[Any]:
    definitions: dict[str, types.Tool] = {}
    handlers: dict[str, Callable[[dict[str, Any]], Contract]] = {}

    def register[Input: Contract](
        name: str,
        description: str,
        request: type[Input],
        result: Any,
        handler: Callable[[Input], Contract],
        *,
        read_only: bool = False,
    ) -> None:
        input_schema = request.model_json_schema()
        if name == "get_context":
            input_schema["properties"]["limit"]["default"] = service.default_context
        definitions[name] = types.Tool(
            name=name,
            description=description,
            input_schema=input_schema,
            output_schema=(
                result.model_json_schema()
                if isinstance(result, type)
                else {"type": "object", **TypeAdapter(result).json_schema()}
            ),
            annotations=types.ToolAnnotations(read_only_hint=read_only, destructive_hint=False),
        )

        def validate_and_run(arguments: dict[str, Any]) -> Contract:
            return handler(request.model_validate(arguments))

        handlers[name] = validate_and_run

    register(
        "save_memory",
        "Grava uma memória. Use request_id para repetir a gravação com segurança.",
        SaveMemory,
        Memory,
        service.save_memory,
    )
    register(
        "get_context",
        "Retorna memórias recentes, metadados e último checkpoint do projeto.",
        ContextInput,
        ContextResult,
        service.get_context,
        read_only=True,
    )
    register(
        "search_memory",
        "Busca literal no projeto ou combina rankings quando mode é hybrid.",
        SearchInput,
        SearchResult | HybridResult,
        service.search_memory,
        read_only=True,
    )
    register(
        "save_checkpoint",
        "Grava um marco de trabalho com estado do Git e próximos passos.",
        SaveCheckpoint,
        Checkpoint,
        service.save_checkpoint,
    )
    register(
        "get_latest_checkpoint",
        "Retorna o checkpoint mais recente do projeto, ou null.",
        ProjectInput,
        LatestCheckpoint,
        service.get_latest_checkpoint,
        read_only=True,
    )
    register(
        "list_projects",
        "Lista projetos por ID crescente; envie next_cursor na próxima chamada.",
        ListProjectsInput,
        ProjectPage,
        service.list_projects,
        read_only=True,
    )

    if service.database.supports_vectors:
        register(
            "summarize_memories",
            "Extrai trechos e identifica os IDs das memórias de origem.",
            SummaryInput,
            DerivedSummary,
            service.summarize_memories,
            read_only=True,
        )

    if isinstance(service.database, PostgresDatabase):
        coordination = CollaborationService(service.database)
        register(
            "register_agent",
            "Register an agent label in a project.",
            collaboration.AgentCommand,
            collaboration.Agent,
            coordination.register_agent,
        )
        register(
            "heartbeat",
            "Update agent presence and optionally renew an active task lease.",
            collaboration.HeartbeatInput,
            collaboration.HeartbeatResult,
            coordination.heartbeat,
        )
        register(
            "create_task",
            "Create a pending project task.",
            collaboration.CreateTaskInput,
            collaboration.Task,
            coordination.create_task,
        )
        register(
            "claim_task",
            "Atomically claim a pending task or reclaim a task after its lease expires.",
            collaboration.ClaimTaskInput,
            collaboration.TaskLease,
            coordination.claim_task,
        )
        register(
            "release_task",
            "Return a task to pending using its active lease.",
            collaboration.LeaseCommand,
            collaboration.Task,
            coordination.release_task,
        )
        register(
            "complete_task",
            "Complete, fail, or cancel a task using its active lease.",
            collaboration.CompleteTaskInput,
            collaboration.Task,
            coordination.complete_task,
        )
        register(
            "list_tasks",
            "List project tasks by ascending ID, with optional status and claimability filters.",
            collaboration.TaskListInput,
            collaboration.TaskPage,
            coordination.list_tasks,
            read_only=True,
        )
        register(
            "send_message",
            "Record a message for another registered agent in the project.",
            collaboration.SendMessageInput,
            collaboration.TaskEvent,
            coordination.send_message,
        )
        register(
            "list_task_events",
            "Read project task transitions and messages for the supplied agent label.",
            collaboration.EventListInput,
            collaboration.EventPage,
            coordination.list_task_events,
            read_only=True,
        )

    async def list_tools(
        _ctx: ServerRequestContext[Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(definitions.values()))

    async def call_tool(
        _ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        handler = handlers.get(params.name)
        if handler is None:
            return _tool_error("Ferramenta desconhecida.")
        try:
            result = await asyncio.to_thread(handler, params.arguments or {})
        except ValidationError as exc:
            fields = definitions[params.name].input_schema["properties"]
            invalid = sorted(
                {
                    error["loc"][0]
                    for error in exc.errors(include_input=False)
                    if error["loc"] and error["loc"][0] in fields
                }
            )
            detail = f" Revise os campos: {', '.join(invalid)}." if invalid else ""
            return _tool_error(f"Argumentos inválidos.{detail}")
        except (CollaborationError, RequestConflict, StorageError) as exc:
            return _tool_error(str(exc))
        return types.CallToolResult(
            structured_content=result.model_dump(mode="json"),
            content=[types.TextContent(type="text", text=result.model_dump_json())],
        )

    return Server(
        "memento",
        version="0.1.0",
        instructions="Use o mesmo slug nas máquinas. Verifique o Git ao retomar um checkpoint.",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def _tool_error(message: str) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=message)], is_error=True
    )
