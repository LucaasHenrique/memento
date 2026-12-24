import re
from hmac import compare_digest
from html import escape
from secrets import token_urlsafe
from uuid import uuid4

from mcp.server.auth.provider import AuthorizationParams, construct_redirect_uri
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from memento.access_models import ProjectRole
from memento.config import PublicSettings
from memento.device_store import ADMIN_SECONDS, DeviceStore, secret_digest
from memento.models import ProjectInput

ADMIN_PATH = "/admin/devices"
ADMIN_COOKIE = "__Host-memento-admin"
ROLES: dict[str, ProjectRole] = {"reader": "reader", "writer": "writer", "admin": "admin"}
OPAQUE = re.compile(r"[A-Za-z0-9_-]{43}")
INVITE = re.compile(r"[A-Za-z0-9_-]{32}")
ROW_ID = re.compile(r"[0-9a-f]{32}")
STYLE = """
:root { color-scheme: light; color: #20241f; background: #f4f2eb;
  font-family: system-ui, sans-serif; }
main { max-width: 55rem; margin: 4rem auto; padding: 0 1.25rem; }
h1, h2 { font-family: Georgia, serif; font-weight: normal; }
section, article { background: #fffefa; border: 1px solid #d4d9ce;
  border-radius: .75rem; padding: 1rem 1.25rem; margin-bottom: 1rem; }
label { display: block; margin: .8rem 0; }
input, textarea, select, button { font: inherit; border-radius: .4rem; padding: .55rem .7rem; }
input, textarea, select { display: block; width: min(100%, 28rem); box-sizing: border-box;
  border: 1px solid #778374; margin-top: .3rem; }
button { background: #244b35; color: #fff; border: 1px solid #244b35; cursor: pointer; }
code { overflow-wrap: anywhere; } small { color: #4f5b50; }
ul { padding-left: 1.2rem; } form { margin: .5rem 0; }
fieldset { border: 1px solid #d4d9ce; border-radius: .4rem; margin: .8rem 0; }
.choice { display: flex; align-items: baseline; gap: .5rem; margin: .35rem 0; }
.choice input { width: auto; margin: 0; }
.project-options { max-height: 14rem; overflow: auto; }
details { margin: .8rem 0; }
summary { cursor: pointer; }
form:has(input[name="scope"][value="all"]:checked) .specific-projects,
form:has(input[name="scope"][value="specific"]:checked) .all-projects { display: none; }
"""
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'self' http://127.0.0.1:* "
        "http://localhost:* http://[::1]:*"
    ),
    # Preserve Origin on same-origin form POSTs and suppress cross-origin referrers.
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}


def page(title: str, content: str, *, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        f'<!doctype html><html lang="en"><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{title} · Memento</title><style>{STYLE}</style>"
        f"<main><h1>{title}</h1>{content}</main></html>",
        status_code=status,
        headers=PAGE_HEADERS,
    )


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303, headers=PAGE_HEADERS)


async def fields(request: Request, origin: str) -> dict[str, str]:
    if request.headers.getlist("origin") != [origin]:
        raise HTTPException(403, "Open the form on the Memento HTTPS origin.")
    if request.headers.get("content-type", "").split(";", 1)[0] != (
        "application/x-www-form-urlencoded"
    ):
        raise HTTPException(415, "Submit the form as URL-encoded fields.")
    form = await request.form()
    data: dict[str, str] = {}
    for key, value in form.multi_items():
        if not isinstance(value, str) or key in data:
            raise HTTPException(400, "Invalid form fields.")
        data[key] = value
    return data


def parse_grants(values: dict[str, str], role: ProjectRole | None) -> dict[str, ProjectRole]:
    selected = [
        ProjectInput(project=name.removeprefix("project:")).project
        for name in values
        if name.startswith("project:")
    ]
    if selected and role is None:
        raise ValueError("Choose a role for the selected projects.")
    grants = dict.fromkeys(selected, role) if role is not None else {}
    overrides: dict[str, ProjectRole] = {}
    for line in values.get("grants", "").splitlines():
        if not line.strip():
            continue
        slug, _, project_role = (part.strip() for part in line.partition(":"))
        project = ProjectInput(project=slug).project
        if project_role not in ROLES or project in overrides:
            raise ValueError("Invalid or repeated project grant.")
        overrides[project] = ROLES[project_role]
    grants.update(overrides)
    if not 1 <= len(grants) <= 50:
        raise ValueError("Choose between one and 50 projects.")
    return grants


def grants_list(grants: dict[str, str], all_projects_role: str | None) -> str:
    if all_projects_role is not None:
        return f"<p>All projects (current and future) · {escape(all_projects_role)}</p>"
    return (
        "<ul>"
        + "".join(
            f"<li><code>{escape(project)}</code> · {escape(role)}</li>"
            for project, role in sorted(grants.items())
        )
        + "</ul>"
    )


def invitation_form(projects: list[str], values: dict[str, str]) -> str:
    all_selected = values.get("scope") == "all"
    specific_checked = "" if all_selected else " checked"
    all_checked = " checked" if all_selected else ""
    role = values.get("role", "reader")
    roles = "".join(
        f'<option value="{value}"{" selected" if role == value else ""}>{value.title()}</option>'
        for value in ROLES
    )
    options = "".join(
        f'<label class="choice"><input type="checkbox" name="project:{escape(slug)}"'
        f"{' checked' if f'project:{slug}' in values else ''}>{escape(slug)}</label>"
        for slug in projects
    )
    details = escape(values.get("grants", "")[:6000])
    open_details = " open" if not projects or details else ""
    return (
        f'<form method="post" action="{ADMIN_PATH}/invite">'
        f'<input type="hidden" name="id" value="{uuid4().hex}">'
        "<fieldset><legend>Project access</legend>"
        '<label class="choice"><input type="radio" name="scope" '
        f'value="specific"{specific_checked}>'
        "Specific projects</label>"
        f'<label class="choice"><input type="radio" name="scope" value="all"{all_checked}>'
        "All projects</label></fieldset>"
        f'<label>Role<select name="role">{roles}</select></label>'
        '<p class="all-projects">This role applies to all current and future projects.</p>'
        '<div class="specific-projects">'
        + (
            f'<fieldset class="project-options"><legend>Projects</legend>{options}</fieldset>'
            if options
            else "<p>No projects yet. Enter a project slug below.</p>"
        )
        + f"<details{open_details}><summary>Add projects or set individual roles</summary>"
        '<label>Project permissions<textarea name="grants" rows="3" maxlength="6000" '
        f'placeholder="springbank:writer">{details}</textarea></label>'
        "<small>Enter one project and role per line. A role entered here overrides the role "
        "chosen above for that project.</small></details></div>"
        "<p><button>Generate code</button></p></form>"
    )


class DevicePages:
    def __init__(self, settings: PublicSettings, store: DeviceStore) -> None:
        self.settings = settings
        self.store = store

    def routes(self) -> list[Route]:
        return [
            Route("/enroll", self.enroll, methods=["GET", "POST"]),
            Route(ADMIN_PATH, self.admin, methods=["GET"]),
            Route(ADMIN_PATH + "/login", self.login, methods=["POST"]),
            Route(ADMIN_PATH + "/logout", self.logout, methods=["POST"]),
            Route(ADMIN_PATH + "/invite", self.invite, methods=["POST"]),
            Route(ADMIN_PATH + "/revoke-invite", self.revoke_invite, methods=["POST"]),
            Route(ADMIN_PATH + "/revoke", self.revoke_device, methods=["POST"]),
        ]

    def _session_digest(self, token: str) -> str:
        return secret_digest(f"{self.settings.admin_digest}:{token}")

    async def _admin_session(self, request: Request) -> str | None:
        cookie = request.cookies.get(ADMIN_COOKIE, "")
        if not OPAQUE.fullmatch(cookie):
            return None
        digest = self._session_digest(cookie)
        return digest if await run_in_threadpool(self.store.admin_session_valid, digest) else None

    def _login_page(self, message: str = "", *, status: int = 200) -> HTMLResponse:
        return page(
            "Device administration",
            f'{message}<section><form method="post" action="{ADMIN_PATH}/login">'
            '<label>Administrator secret<input name="password" type="password" required '
            'maxlength="128" autocomplete="current-password"></label>'
            "<button>Sign in</button></form></section>",
            status=status,
        )

    async def login(self, request: Request) -> Response:
        data = await fields(request, self.settings.origin)
        supplied = data.get("password", "")
        if len(supplied) > 128 or not compare_digest(
            secret_digest(supplied), self.settings.admin_digest
        ):
            return self._login_page("<p>Invalid administrator secret.</p>", status=401)
        old_session = await self._admin_session(request)
        if old_session:
            await run_in_threadpool(self.store.remove_admin_session, old_session)
        cookie = token_urlsafe(32)
        await run_in_threadpool(self.store.create_admin_session, self._session_digest(cookie))
        response = redirect(ADMIN_PATH)
        response.set_cookie(
            ADMIN_COOKIE,
            cookie,
            max_age=ADMIN_SECONDS,
            secure=True,
            httponly=True,
            samesite="strict",
        )
        return response

    async def logout(self, request: Request) -> Response:
        await fields(request, self.settings.origin)
        session = await self._admin_session(request)
        if session:
            await run_in_threadpool(self.store.remove_admin_session, session)
        response = redirect(ADMIN_PATH)
        response.delete_cookie(ADMIN_COOKIE, secure=True, httponly=True, samesite="strict")
        return response

    async def _panel(
        self, message: str = "", *, status: int = 200, form: dict[str, str] | None = None
    ) -> HTMLResponse:
        projects = await run_in_threadpool(self.store.project_slugs)
        invitations = await run_in_threadpool(self.store.invites)
        installations = await run_in_threadpool(self.store.installations)
        pending = []
        for row in invitations:
            expiry = row["expires_at"].strftime("%Y-%m-%d %H:%M UTC")
            pending.append(
                f"<article><small>Expires {expiry}</small>"
                f"{grants_list(row['grants'], row['all_projects_role'])}"
                f'<form method="post" action="{ADMIN_PATH}/revoke-invite">'
                f'<input type="hidden" name="id" value="{escape(row["id"])}">'
                "<button>Revoke invitation</button></form></article>"
            )
        devices = []
        for row in installations:
            active = row["revoked_at"] is None
            control = (
                f'<form method="post" action="{ADMIN_PATH}/revoke">'
                f'<input type="hidden" name="id" value="{escape(row["id"])}">'
                "<button>Revoke access</button></form>"
                if active
                else ""
            )
            devices.append(
                f"<article><strong>{escape(row['name'])}</strong> · "
                f"{escape(row['agent'] or 'MCP client')} · {'Allowed' if active else 'Revoked'}"
                f"{grants_list(row['grants'], row['all_projects_role'])}{control}</article>"
            )
        return page(
            "Device administration",
            f'<form method="post" action="{ADMIN_PATH}/logout"><button>Sign out</button></form>'
            f"{message}<section><h2>Create invitation</h2>"
            + invitation_form(projects, form or {})
            + "</section><h2>Pending invitations</h2>"
            + ("".join(pending) if pending else "<p>No pending invitations.</p>")
            + "<h2>Device installations</h2>"
            + ("".join(devices) if devices else "<p>No registered installations.</p>"),
            status=status,
        )

    async def admin(self, request: Request) -> Response:
        if await self._admin_session(request) is None:
            return self._login_page()
        return await self._panel()

    async def _admin_fields(self, request: Request) -> dict[str, str]:
        if await self._admin_session(request) is None:
            raise HTTPException(401, "Sign in as an administrator.")
        return await fields(request, self.settings.origin)

    async def invite(self, request: Request) -> Response:
        data = await self._admin_fields(request)
        try:
            if not ROW_ID.fullmatch(data.get("id", "")):
                raise ValueError("Invalid invitation form.")
            scope = data.get("scope", "specific")
            role = ROLES.get(data.get("role", ""))
            if scope == "all" and role is not None:
                grants, all_projects_role = {}, role
            elif scope == "specific":
                grants, all_projects_role = parse_grants(data, role), None
            else:
                raise ValueError("Choose a valid project scope and role.")
        except ValueError:
            return await self._panel(
                "<p>Choose a valid role and scope. Select up to 50 specific projects.</p>",
                status=400,
                form=data,
            )
        code = await run_in_threadpool(
            self.store.create_invite, data["id"], grants, all_projects_role=all_projects_role
        )
        if code is None:
            return await self._panel("<p>This invitation was already created.</p>", status=409)
        return await self._panel(
            "<section><h2>Invitation code</h2>"
            f"<p><code>{escape(code)}</code></p>"
            "<p>Share it with the intended user. It expires in 15 minutes.</p></section>",
            status=201,
        )

    async def revoke_invite(self, request: Request) -> Response:
        data = await self._admin_fields(request)
        if ROW_ID.fullmatch(data.get("id", "")):
            await run_in_threadpool(self.store.revoke_invite, data["id"])
        return redirect(ADMIN_PATH)

    async def revoke_device(self, request: Request) -> Response:
        data = await self._admin_fields(request)
        if ROW_ID.fullmatch(data.get("id", "")):
            await run_in_threadpool(self.store.revoke_installation, data["id"])
        return redirect(ADMIN_PATH)

    async def enroll(self, request: Request) -> Response:
        data = await fields(request, self.settings.origin) if request.method == "POST" else {}
        handle = data.get("request", "") if data else request.query_params.get("request", "")
        agent = None
        if OPAQUE.fullmatch(handle):
            agent = await run_in_threadpool(self.store.agent_name, handle)
        if agent is None:
            return page(
                "Connect an agent", "<p>Start the MCP login again from your agent.</p>", status=400
            )
        message = ""
        status = 200
        name = data.get("name", "").strip()
        if request.method == "POST":
            invite = data.get("invite", "").strip()
            enrollment = None
            if 1 <= len(name) <= 100 and name.isprintable() and INVITE.fullmatch(invite):
                enrollment = await run_in_threadpool(self.store.enroll, handle, invite, name)
            if enrollment is not None:
                code, raw_params = enrollment
                params = AuthorizationParams.model_validate(raw_params)
                return redirect(
                    construct_redirect_uri(
                        str(params.redirect_uri),
                        code=code,
                        state=params.state,
                        iss=self.store.issuer,
                    )
                )
            message = "<p>Check the device name and use a valid, unused invitation.</p>"
            status = 400
        return page(
            "Connect an agent",
            f"<section><p>Authorize <strong>{escape(agent)}</strong> on this device.</p>{message}"
            '<form method="post" action="/enroll">'
            f'<input type="hidden" name="request" value="{escape(handle)}">'
            f'<label>Device name<input name="name" maxlength="100" value="{escape(name)}" '
            "required></label>"
            '<label>Invitation code<input name="invite" type="password" required '
            'autocomplete="off" maxlength="32"></label>'
            "<button>Allow access</button></form></section>",
            status=status,
        )
