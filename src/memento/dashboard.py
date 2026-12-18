from collections.abc import Callable
from pathlib import Path

from mcp.server.auth.middleware.auth_context import get_access_token
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from memento.access_models import DeleteInput, ExportInput, ProjectRole
from memento.collaboration_models import TaskListInput
from memento.database import StorageError
from memento.identity import OAUTH_SCOPE, AccessDenied, Identity, authenticated_identity
from memento.models import Contract, ListProjectsInput, ProjectInput
from memento.services.access import AccessService
from memento.services.collaboration import CollaborationService
from memento.services.dashboard import (
    AgentListInput,
    DashboardService,
    MemoryListInput,
    Overview,
    RecordListInput,
    TimelineInput,
)

ASSETS = Path(__file__).with_name("web")
PAGE_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def dashboard_routes(access: AccessService) -> list[Route]:
    dashboard = DashboardService(access.database)
    collaboration = CollaborationService(access.database)

    def asset(filename: str, media_type: str) -> Callable[[Request], Response]:
        def serve(_request: Request) -> Response:
            return FileResponse(ASSETS / filename, media_type=media_type, headers=PAGE_HEADERS)

        return serve

    routes = [
        Route("/dashboard", asset("index.html", "text/html")),
        Route("/dashboard/app.js", asset("app.js", "text/javascript")),
        Route("/dashboard/style.css", asset("style.css", "text/css")),
    ]

    def register[Input: Contract](
        name: str,
        input_model: type[Input],
        run: Callable[[Input, Identity, ProjectRole], Contract],
        *,
        required: ProjectRole = "reader",
    ) -> None:
        def dispatch(body: bytes, identity: Identity) -> Contract:
            payload = input_model.model_validate_json(body)
            role: ProjectRole = "reader"
            if isinstance(payload, ProjectInput):
                role = access.require(identity, payload.project, f"dashboard_{name}", required)
            elif name != "projects":
                raise AccessDenied("No project scope.")
            return run(payload, identity, role)

        async def handle(request: Request) -> Response:
            def error(status: int, message: str) -> JSONResponse:
                headers = dict(PAGE_HEADERS)
                if status == 401:
                    headers["WWW-Authenticate"] = "Bearer"
                return JSONResponse({"error": message}, status_code=status, headers=headers)

            token = get_access_token()
            if token is None:
                return error(401, "A valid access token is required.")
            if OAUTH_SCOPE not in token.scopes:
                return error(403, "The token is missing the memento scope.")
            try:
                identity = authenticated_identity()
                body = await request.body()
                result = await run_in_threadpool(dispatch, body, identity)
            except ValidationError:
                return error(400, "Invalid request parameters.")
            except AccessDenied:
                return error(403, "Access denied for this project and operation.")
            except StorageError:
                return error(503, "The database is temporarily unavailable.")
            return JSONResponse(result.model_dump(mode="json"), headers=PAGE_HEADERS)

        routes.append(Route(f"/dashboard/api/{name}", handle, methods=["POST"]))

    register(
        "projects",
        ListProjectsInput,
        lambda payload, actor, _: access.list_projects(actor, payload),
    )
    register(
        "overview",
        ProjectInput,
        lambda payload, _, role: Overview(
            role=role,
            metrics=access.metrics(payload) if role == "admin" else None,
        ),
    )
    register("memories", MemoryListInput, lambda payload, *_: dashboard.memories(payload))
    register("checkpoints", RecordListInput, lambda payload, *_: dashboard.checkpoints(payload))
    register("tasks", TaskListInput, lambda payload, *_: collaboration.list_tasks(payload))
    register("agents", AgentListInput, lambda payload, *_: dashboard.agents(payload))
    register(
        "timeline",
        TimelineInput,
        lambda payload, actor, _: dashboard.timeline(payload, actor.agent),
    )
    register("export", ExportInput, lambda payload, *_: access.export(payload), required="admin")
    register(
        "delete-memory",
        DeleteInput,
        lambda payload, *_: access.delete_memory(payload),
        required="admin",
    )
    return routes
