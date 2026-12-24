# Memento

Memento is a self-hosted MCP server that shares persistent memories and
checkpoints across coding agents. Run the server on a VM and connect agents
on your laptop or worker VMs over a private network or a public HTTPS endpoint.
Sync the code separately with Git. The server needs no LLM or model credentials.
Native agent sessions, processes, and local files stay on their original machines.

## Deploy with PostgreSQL

The default Compose deployment uses PostgreSQL with pgvector and publishes
MCP only on `127.0.0.1:8000`. Set up the database passwords before starting
the service. If you already have a SQLite volume, follow the migration
procedure to keep its data. [VM setup and migration](docs/operations.md) · [Upgrade an existing installation](docs/operations.md#upgrade-an-existing-memento-deployment)

## Optional remote installation modes

Choose one Compose profile for remote access. Both run Memento with PostgreSQL.

| Mode | MCP endpoint | How devices get access |
| --- | --- | --- |
| [Private network with Headscale](#private-network-with-headscale) | Private HTTP address inside the tailnet | The administrator approves each device in Headscale. Approved devices can read and write all projects. |
| [Public network with HTTPS and invitations](#public-network-with-https-and-invitations) | Public HTTPS URL with OAuth | The administrator issues a one-use code for specific projects or the whole hub. Each agent installation can be revoked in the browser. |

### Private network with Headscale

Docker Compose runs Headscale, Memento, and PostgreSQL together. Tailscale
clients register at the public Headscale HTTPS URL. Approved devices reach
Memento at its private tailnet address.

#### Prepare and start the VM

Use a Linux VM with kernel 5.7 or newer, `/dev/net/tun`, Docker Engine 28 or
newer with Compose, and OpenSSL. Point a DNS name such as
`headscale.example.com` to the VM's public IP. Allow inbound TCP 443 for
Headscale and keep MCP (8000) and PostgreSQL (5432) private.

In the Memento checkout on the VM, create these files once for a fresh
installation. Reuse the existing password files when keeping a database volume.

```sh
install -d -m 0700 data/secrets
(
    umask 077
    set -eC
    openssl rand -hex 32 > data/secrets/postgres-admin
    openssl rand -hex 32 > data/secrets/postgres-app
) && chmod 0444 data/secrets/postgres-admin data/secrets/postgres-app
```

Set these values in `.env`, substituting your own hostname.

```dotenv
COMPOSE_FILE=compose.yaml:compose.headscale-single-vm.yaml
MEMENTO_HEADSCALE_HOSTNAME=headscale.example.com
```

Start the containers and create the Headscale user once.

```sh
docker compose up -d --build
docker compose exec headscale headscale users create owner
```

From your laptop, check that the controller responds with `{"status":"pass"}`
over HTTPS.

```sh
curl -fsS https://headscale.example.com/health
```

#### Enroll the hub

On the VM, start the hub's Tailscale registration. Leave this terminal open
and open the registration URL it prints.

```sh
docker compose exec tailscale tailscale up \
  --login-server=https://headscale.example.com \
  --advertise-tags=tag:memento-hub --accept-dns=false
```

In a second Bash terminal on the VM, from the same checkout, run the command
below. When prompted, paste only the `hskey-authreq-…` code from the page and
press Enter.

```bash
read -r -p 'Paste the Auth ID: ' AUTH_ID && \
  docker compose exec headscale headscale auth register --user owner --auth-id "$AUTH_ID"
```

Once Headscale reports that the node is registered, check the private MCP URL.

```sh
unset AUTH_ID
docker compose up -d --wait
docker compose logs --tail=20 tailnet
```

The `MCP endpoint` line shows a URL such as `http://100.64.0.10:8000/mcp`.
Use that URL on approved remote devices.

#### Enroll a laptop or worker VM

Install Tailscale on the device. Run this command on that device to add the
Headscale profile and request the client tag.

```sh
sudo tailscale login --login-server=https://headscale.example.com \
  --advertise-tags=tag:memento-client
```

Open the registration URL from that device and use the same
[approval command](#enroll-the-hub) on the VM with the new Auth ID. On the
device, check that `tailscale status` lists `memento-hub`. Each approved
device can read and write all projects in this configuration.

#### Connect Codex or OpenCode

On the approved device, register the URL from the hub's logs once. If the
agent already has a `memento` entry, update its URL in the agent's configuration.

```sh
codex mcp add memento --url http://100.64.0.10:8000/mcp
codex mcp list
```

```sh
opencode mcp add memento --global --url http://100.64.0.10:8000/mcp
opencode mcp list
```

On a fresh hub, ask the agent to save a test checkpoint under a shared
project slug. Open another session and read it back using that slug.
For daily use, keep the Headscale profile connected and open the agent as usual.
[Deployment details and device revocation](docs/headscale.md)

### Public network with HTTPS and invitations

1. Point a public DNS hostname such as `memento.example.com` at the VM and
   allow inbound TCP 443. Set up the [PostgreSQL passwords, TLS certificate,
   and administrator secret](docs/public.md#prepare-the-host).
2. Set the Compose profile and public MCP URL in `.env`.

   ```dotenv
   COMPOSE_FILE=compose.yaml:compose.public.yaml
   MEMENTO_PUBLIC_RESOURCE=https://memento.example.com/mcp
   ```

3. Start Memento and PostgreSQL.

   ```sh
   docker compose up -d --build --wait
   ```

4. Open `https://memento.example.com/admin/devices` and sign in using the
   random secret you saved in `data/security/admin` on the VM in step 1.
5. Under **Project access**, choose **Specific projects** and check the
   projects the agent can use, or choose **All projects** for current and future
   projects. Pick **Writer** for read and write access, then select **Generate code**.
   The invitation is valid for one use within 15 minutes.
6. [Register the public MCP URL in Codex or OpenCode](docs/public.md#connect-codex-or-opencode).
   In the OAuth browser prompt, enter the device name and invitation code.
   The installation appears in the admin panel, where you can revoke it.

[Public deployment and invitation setup](docs/public.md)

## Run locally with SQLite

Install Python 3.12 or newer and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```sh
uv sync --locked
uv run --locked python -m memento
```

The default Streamable HTTP endpoint is `http://127.0.0.1:8000/mcp`.
The smoke test starts its own server and uses a temporary database.

```sh
uv run --locked python scripts/smoke_test.py
```

### Configuration

Export the variables in your shell, or copy [.env.example](.env.example) to
`.env` and run `uv run --locked --env-file .env python -m memento`.

| Variable | Local default | Use |
| --- | --- | --- |
| `MEMENTO_HOST` | `127.0.0.1` | Address to listen on. Use `0.0.0.0` inside the container. |
| `MEMENTO_PORT` | `8000` | HTTP port. |
| `MEMENTO_DB` | `./data/memory.db` | SQLite file on local storage. |
| `MEMENTO_LOG_LEVEL` | `INFO` | Runtime log level. |
| `MEMENTO_MAX_CONTEXT` | `20` | Default context limit, from 1 to 50. |
| `MEMENTO_TUNNEL_PORT` | Unset | Alternative local SSH tunnel port accepted in Host and Origin headers. |
| `MEMENTO_POSTGRES_DSN` | Unset | Enables the PostgreSQL backend, which requires pgvector. |
| `MEMENTO_POSTGRES_PASSWORD_FILE` | Unset | Reads the PostgreSQL password from a one-line UTF-8 file. |
| `MEMENTO_MODEL_DIR` | Unset | Loads the local semantic model when using PostgreSQL. |

## MCP tools

| Tool | Use |
| --- | --- |
| `save_memory` | Saves the project, agent, category, title, and content. Returns the record with its ID. |
| `get_context` | Returns recent memories, the latest checkpoint, and project metadata. Accepts a `limit` up to 50. |
| `search_memory` | Searches for a substring in titles or content and supports optional hybrid search. The category filter is optional. The limit defaults to 20 and can be raised to 50. |
| `save_checkpoint` | Saves a summary, progress, pending work, blockers, Git state, files, and next steps. Returns the record with its ID. |
| `get_latest_checkpoint` | Returns `checkpoint`, which is `null` when the project has no checkpoint. |
| `list_projects` | Lists projects by ascending ID. The default page size is 50, the maximum is 100, and `next_cursor` is returned when another page is available. |
| `summarize_memories` | Available with PostgreSQL. Returns excerpts from recent memories with their original IDs. |

Use a stable project slug such as `springbank`. The first write creates the
project and uses the slug as its initial name. Categories are `decision`,
`discovery`, `bugfix`, `note`, and `task`. Each write accepts an optional
`request_id` scoped to the project and record type. Retrying with the same
payload returns the original record. Reusing a key with different data returns
a conflict.

Memory content is limited to 10,000 characters. Each checkpoint array accepts
up to eight items. Provide relative paths with `/` and the full Git commit hash
when available. Context and text search sort by descending ID. Hybrid search
combines text and vector similarity rankings. `has_more` signals that additional
results exist. Context and hybrid search cap the structured JSON response at
30,000 characters and report budget truncation with `truncated_by_budget`.

## VM deployment, SSH, and data recovery

Compose stores the database in a persistent volume on the VM. With the default
loopback deployment, connect from the laptop over an SSH tunnel. Any client
that can reach the loopback endpoint can read and write every project.
[Security](docs/security.md)

From a client machine with Codex CLI and SSH access to the hub, launch Codex
and open the tunnel in one command.

```sh
./scripts/connect-codex.sh user@hub-vm
```

Use the same project slug on each machine. On a fresh client, you can copy
just the launcher. [Client quick start](docs/integration.md#quick-connect-from-a-new-machine)

- [VM operations, backup, and restore](docs/operations.md)
- [Codex integration and laptop → VM → laptop walkthrough](docs/integration.md)
- [Example instructions for projects using Memento](docs/consumer-agents.md)
- [PostgreSQL, migration, and semantic memory](docs/semantic.md)
- [Distributed task coordination and messaging](docs/collaboration.md)
- [Authenticated HTTPS deployment](docs/authentication.md)
- [Management dashboard](docs/dashboard.md)
- [Architecture and contracts](docs/architecture.md)
- [Progress and verification results](docs/progress.md)

## Quality checks

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -q
```

[MIT license](LICENSE).
