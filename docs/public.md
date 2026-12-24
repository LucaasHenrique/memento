# Public HTTPS with device invitations

Publish `https://memento.example.com/mcp` for agents that need to reach
Memento over the internet. An administrator creates a one-use invitation
with project permissions. The person setting up the agent redeems the
invitation in the agent's OAuth browser flow. The device installation then
appears in the admin panel and can be revoked independently.

This profile uses PostgreSQL, TLS, and the MCP SDK's OAuth authorization-code
flow with S256 PKCE. It supports dynamic registration for native clients
with loopback callbacks. Each token is issued specifically for this MCP URL.
[Authorization specification](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)

## Prepare the host

Use Docker Engine 28 or newer with Compose 2.24.4 or later. Assign a public
DNS hostname to the server and allow inbound TCP 443. The port must be
available on the host. This profile terminates
TLS directly. PostgreSQL stays on Docker's internal network. Choose the
[private Headscale profile](headscale.md) when your agents can join a private
tailnet.

On the server, create the
[PostgreSQL password files](operations.md#private-postgresql-deployment) for
a new install. Reuse the files and Compose project name for an existing
database volume.

Place the certificate's full chain at `data/security/tls.pem` and its private
key at `data/security/tls.key`. The certificate must cover the public
hostname and be trusted by the agent machine. Set up renewal with your
certificate provider. Keep the secrets directory private on the host and
make the files readable by their container user.

From the checkout, create a random administrator secret once. Keep a copy
in your password manager for the admin page.

```sh
install -d -m 0700 data/security
(
    umask 077
    set -C
    openssl rand -hex 32 > data/security/admin
) && chmod 0444 data/security/admin data/security/tls.pem data/security/tls.key
```

Set the canonical resource URL in `.env`.

```dotenv
COMPOSE_FILE=compose.yaml:compose.public.yaml
MEMENTO_PUBLIC_RESOURCE=https://memento.example.com/mcp
```

Start both services.

```sh
docker compose up -d --build --wait
```

A request to `/mcp` without credentials receives HTTP 401 and advertises the
OAuth metadata for the agent. To apply a certificate or admin secret
replacement, recreate Memento with `docker compose up -d --force-recreate --wait memento`.
Changing the administrator secret expires existing browser admin sessions.

## Create an invitation

1. Open `https://memento.example.com/admin/devices` and sign in with the
   administrator secret.
2. Under **Project access**, choose a scope and role.
   - **Specific projects** lets you check projects that already exist. The
     chosen role applies to each checked project. Open **Add projects or set
     individual roles** to enter a new slug or assign a different role, such
     as `springbank:writer` or `archive:reader`.
   - **All projects** applies the selected role to every project, including
     projects created after enrollment. With the Writer or Admin role, the
     agent can initialize a new project through its first memory, checkpoint,
     or agent registration.
3. Select **Generate code**. The panel displays the code and the access it
   grants. Use **Copy code** to share it privately with the intended user.
   The code expires after 15 minutes or upon its first successful redemption.

The available project roles are
[reader, writer, and admin](authentication.md#assign-project-permissions).
The project role `admin` grants project-level MCP permissions. The
device administration page uses the separate administrator secret. To change
an existing installation's scope, revoke it and enroll with a new invitation.

## Connect Codex or OpenCode

On the device, register the public URL with the agent you use.

```sh
codex mcp add memento --url https://memento.example.com/mcp
```

Codex opens the OAuth login when it adds the server. Run
`codex mcp login memento` to start a new login for an existing entry.

```sh
opencode mcp add memento --global --url https://memento.example.com/mcp
opencode mcp auth memento
```

Update an existing `memento` entry if it uses a different URL. Open the
agent's login page, enter a device name and paste the invitation code.
The browser returns to the agent, which stores its own OAuth credentials.
Check the new entry under **Device installations**, then open the agent and
save or read a checkpoint in an authorized project.
[Codex MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) ·
[OpenCode remote MCP](https://opencode.ai/docs/mcp-servers/#oauth)

Access tokens last 15 minutes and refresh tokens rotate on use. After
30 days without refreshing, enroll again with a new invitation. Tokens
are bearer credentials. The device name and client label identify the
installation in the panel and the credentials can be used by whoever holds
them. Authentication and refresh credentials belong in the client credential
store. Enter invitation codes in the browser form.

## Revoke a device

In **Device installations**, select **Revoke access** for the intended
installation. Future MCP calls and token refreshes from that installation
fail. Requests already authorized may finish. Revoke a pending invitation
before it is redeemed if you shared it with the wrong recipient.

An end-to-end check uses two invitations for different installations. Verify
that both can read an allowed project, that a reader cannot write, and that a
second installation still connects after the first is revoked. Keep backups
of the database and protect them as described in the
[operations guide](operations.md#postgresql-backup-and-restore).
