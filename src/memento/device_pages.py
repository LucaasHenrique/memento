import re
from hmac import compare_digest
from html import escape
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

from mcp.server.auth.provider import AuthorizationParams, construct_redirect_uri
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from memento.access_models import ProjectRole
from memento.config import PublicSettings
from memento.device_store import ADMIN_SECONDS, DeviceStore, secret_digest
from memento.models import ProjectInput

ADMIN_PATH = "/admin/devices"
ASSETS = Path(__file__).with_name("web")
ADMIN_COOKIE = "__Host-memento-admin"
ROLES: dict[str, ProjectRole] = {"reader": "reader", "writer": "writer", "admin": "admin"}
OPAQUE = re.compile(r"[A-Za-z0-9_-]{43}")
INVITE = re.compile(r"[A-Za-z0-9_-]{32}")
ROW_ID = re.compile(r"[0-9a-f]{32}")
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'self' http://127.0.0.1:* "
        "http://localhost:* http://[::1]:*"
    ),
    # Preserve Origin on same-origin form POSTs and suppress cross-origin referrers.
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}


def page(
    title: str,
    content: str,
    *,
    status: int = 200,
    sign_out: str = "",
    copy_code: bool = False,
) -> HTMLResponse:
    if sign_out:
        main = (
            f'<main class="shell workspace"><div class="page-heading"><h1>{title}</h1>'
            "<p>Manage the agents that can connect to this hub.</p></div>"
            f"{content}</main>"
        )
    else:
        main = (
            '<main class="access-shell"><div class="panel access-panel">'
            f"<h1>{title}</h1>{content}</div></main>"
        )
    script = f'<script src="{ADMIN_PATH}/panel.js" defer></script>' if copy_code else ""
    return HTMLResponse(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{title} · Memento</title><link rel="stylesheet" href="{ADMIN_PATH}/panel.css">'
        f'{script}</head><body><header class="topbar"><div class="shell">'
        f'<a class="brand" href="{ADMIN_PATH}"><span class="brand-mark" aria-hidden="true"></span>'
        f"Memento</a>{sign_out}</div></header>{main}</body></html>",
        status_code=status,
        headers=PAGE_HEADERS,
    )


def panel_style(_request: Request) -> FileResponse:
    return FileResponse(ASSETS / "devices.css", media_type="text/css", headers=PAGE_HEADERS)


def panel_script(_request: Request) -> FileResponse:
    return FileResponse(ASSETS / "devices.js", media_type="text/javascript", headers=PAGE_HEADERS)


def notice(message: str) -> str:
    return f'<p class="notice" role="alert">{escape(message)}</p>'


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
        return (
            '<ul class="grants"><li class="hub-grant">All projects (current and future)'
            f'<span class="grant-role">{escape(all_projects_role)}</span></li></ul>'
        )
    return (
        '<ul class="grants">'
        + "".join(
            f'<li><code>{escape(project)}</code><span class="grant-role">{escape(role)}</span></li>'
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
        f'<label class="project-choice"><input type="checkbox" name="project:{escape(slug)}"'
        f"{' checked' if f'project:{slug}' in values else ''}>{escape(slug)}</label>"
        for slug in projects
    )
    details = escape(values.get("grants", "")[:6000])
    open_details = " open" if not projects or details else ""
    return (
        f'<form method="post" action="{ADMIN_PATH}/invite">'
        f'<input type="hidden" name="id" value="{uuid4().hex}">'
        '<div class="panel-body form-fields"><fieldset class="scope-options">'
        "<legend>Project access</legend>"
        '<label class="scope-card"><input type="radio" name="scope" '
        f'value="specific"{specific_checked}>'
        "<span><strong>Specific projects</strong><small>Choose which projects to share.</small>"
        "</span></label>"
        f'<label class="scope-card"><input type="radio" name="scope" value="all"{all_checked}>'
        "<span><strong>All projects</strong><small>Includes future projects.</small>"
        "</span></label></fieldset>"
        '<label class="field"><span class="field-label">Role</span>'
        f'<select name="role">{roles}</select></label>'
        '<p class="all-projects">This role applies to the entire hub.</p>'
        '<div class="specific-projects">'
        + (
            '<fieldset class="project-options"><legend>Projects</legend>'
            f'<div class="project-list">{options}</div></fieldset>'
            if options
            else "<p>Enter a project slug below to create its first grant.</p>"
        )
        + f"<details{open_details}><summary>Add projects or set individual roles</summary>"
        '<label class="field"><span class="field-label">Project permissions</span>'
        '<textarea name="grants" rows="3" maxlength="6000" '
        f'placeholder="springbank:writer">{details}</textarea></label>'
        "<small>Use one project and role per line. These roles override the role above "
        "for the listed projects.</small></details></div></div>"
        '<div class="panel-footer"><button class="button primary">Generate code</button></div>'
        "</form>"
    )


def revoke_button(action: str, label: str, identifier: str) -> str:
    return (
        f'<form method="post" action="{ADMIN_PATH}/{action}">'
        f'<input type="hidden" name="id" value="{escape(identifier)}">'
        f'<button class="button destructive">{label}</button></form>'
    )


class DevicePages:
    def __init__(self, settings: PublicSettings, store: DeviceStore) -> None:
        self.settings = settings
        self.store = store

    def routes(self) -> list[Route]:
        return [
            Route("/enroll", self.enroll, methods=["GET", "POST"]),
            Route(ADMIN_PATH, self.admin, methods=["GET"]),
            Route(ADMIN_PATH + "/panel.css", panel_style),
            Route(ADMIN_PATH + "/panel.js", panel_script),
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
            "<p>Enter the administrator secret to manage devices and invitations.</p>"
            f'{message}<form class="form-fields" method="post" action="{ADMIN_PATH}/login">'
            '<label class="field"><span class="field-label">Administrator secret</span>'
            '<input name="password" type="password" required '
            'maxlength="128" autocomplete="current-password"></label>'
            '<button class="button primary">Sign in</button></form>',
            status=status,
        )

    async def login(self, request: Request) -> Response:
        data = await fields(request, self.settings.origin)
        supplied = data.get("password", "")
        if len(supplied) > 128 or not compare_digest(
            secret_digest(supplied), self.settings.admin_digest
        ):
            return self._login_page(notice("Invalid administrator secret."), status=401)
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
        self,
        message: str = "",
        *,
        status: int = 200,
        form: dict[str, str] | None = None,
        copy_code: bool = False,
    ) -> HTMLResponse:
        projects = await run_in_threadpool(self.store.project_slugs)
        invitations = await run_in_threadpool(self.store.invites)
        installations = await run_in_threadpool(self.store.installations)
        installations.sort(key=lambda row: row["revoked_at"] is not None)
        pending = []
        for row in invitations:
            expires = row["expires_at"]
            expiry = expires.strftime("%d %b %Y, %H:%M UTC")
            control = revoke_button("revoke-invite", "Revoke invitation", row["id"])
            pending.append(
                '<article class="entry">'
                f'<time datetime="{expires.isoformat()}">Expires {expiry}</time>'
                '<div class="entry-bottom">'
                f"{grants_list(row['grants'], row['all_projects_role'])}{control}"
                "</div></article>"
            )
        devices = []
        active_count = 0
        for row in installations:
            active = row["revoked_at"] is None
            active_count += active
            control = revoke_button("revoke", "Revoke access", row["id"]) if active else ""
            added = row["created_at"].strftime("%d %b %Y")
            devices.append(
                '<article class="entry"><div class="entry-heading">'
                f'<div class="entry-identity"><h3>{escape(row["name"])}</h3>'
                f"<small>{escape(row['agent'] or 'MCP client')} · Added {added}</small></div>"
                f'<span class="chip {"active" if active else "revoked"}">'
                f"{'Allowed' if active else 'Revoked'}</span></div>"
                '<div class="entry-bottom">'
                f"{grants_list(row['grants'], row['all_projects_role'])}{control}"
                "</div></article>"
            )
        return page(
            "Device access",
            f'{message}<div class="dashboard-grid">'
            '<section class="panel" aria-labelledby="create-invitation">'
            '<div class="panel-heading"><h2 id="create-invitation">Create invitation</h2></div>'
            + invitation_form(projects, form or {})
            + '</section><div class="records">'
            '<section class="panel" aria-labelledby="installations-title">'
            '<div class="panel-heading"><h2 id="installations-title">Device installations</h2>'
            f'<span class="chip">{active_count} active</span></div>'
            + ("".join(devices) if devices else '<p class="empty">No registered installations.</p>')
            + '</section><section class="panel" aria-labelledby="pending-title">'
            '<div class="panel-heading"><h2 id="pending-title">Pending invitations</h2>'
            f'<span class="chip">{len(invitations)} pending</span></div>'
            + ("".join(pending) if pending else '<p class="empty">No pending invitations.</p>')
            + "</section></div></div>",
            status=status,
            sign_out=(
                f'<form method="post" action="{ADMIN_PATH}/logout">'
                '<button class="button sign-out">Sign out</button></form>'
            ),
            copy_code=copy_code,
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
                notice("Choose a valid role and scope. Select up to 50 specific projects."),
                status=400,
                form=data,
            )
        code = await run_in_threadpool(
            self.store.create_invite, data["id"], grants, all_projects_role=all_projects_role
        )
        if code is None:
            return await self._panel(notice("This invitation was already created."), status=409)
        return await self._panel(
            '<section class="invitation-result" aria-labelledby="invitation-title">'
            '<h2 id="invitation-title">Invitation code</h2>'
            "<p>Share this code with the intended user. It expires in 15 minutes.</p>"
            f'<div class="code-row"><code id="invitation-code">{escape(code)}</code>'
            '<button class="button secondary" id="copy-invitation" type="button" hidden>'
            'Copy code</button><span class="copy-status" id="copy-status" role="status"></span>'
            "</div>" + grants_list(grants, all_projects_role) + "</section>",
            status=201,
            copy_code=True,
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
            message = notice("Check the device name and use a valid, unused invitation.")
            status = 400
        return page(
            "Connect an agent",
            f"<p>Authorize <strong>{escape(agent)}</strong> on this device.</p>{message}"
            '<form class="form-fields" method="post" action="/enroll">'
            f'<input type="hidden" name="request" value="{escape(handle)}">'
            '<label class="field"><span class="field-label">Device name</span>'
            f'<input name="name" maxlength="100" value="{escape(name)}" required></label>'
            '<label class="field"><span class="field-label">Invitation code</span>'
            '<input name="invite" type="password" required autocomplete="off" maxlength="32">'
            '</label><button class="button primary">Allow access</button></form>',
            status=status,
        )
