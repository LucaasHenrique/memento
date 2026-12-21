# Memento

Memento is a self-hosted MCP server that shares persistent memories and
checkpoints across coding agents. Run the server on a VM and connect your laptop
or worker VMs over Headscale or SSH. Sync the code separately with Git. The server needs no LLM or model
credentials. Native agent sessions, processes, and local files stay on their
original machines.

## Deploy with PostgreSQL

The default Compose deployment uses PostgreSQL with pgvector and publishes
MCP only on `127.0.0.1:8000`. Set up the database passwords before starting
the service. If you already have a SQLite volume, follow the migration
procedure to keep its data. [VM setup and migration](docs/operations.md) · [Upgrade an existing installation](docs/operations.md#upgrade-an-existing-memento-deployment)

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

## Connect over a private Headscale network

Run Headscale, Memento and PostgreSQL on one VM with Docker Compose. Approve
devices in Headscale and point Codex or OpenCode at the private MCP URL.
[Single-VM deployment and device approval](docs/headscale.md)

## VM deployment, SSH, and data recovery

Compose stores the database in a persistent volume on the VM. Connect from the
laptop over an SSH tunnel. Any client that can reach
the endpoint can read and write every project. Keep the endpoint private.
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
