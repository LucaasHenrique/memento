# Agent Memory

Agent Memory is a self-hosted MCP server that shares persistent memories and
checkpoints across coding agents. Run the server on a VM, reach it from your laptop
over SSH, and sync the code separately with Git. The server needs no LLM or model
credentials. Native agent sessions, processes, and local files stay on their
original machines.

## Run locally

Install Python 3.12 or newer and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```sh
uv sync --locked
uv run --locked python -m agent_memory
```

The default Streamable HTTP endpoint is `http://127.0.0.1:8000/mcp`.
The smoke test starts its own server and uses a temporary database.

```sh
uv run --locked python scripts/smoke_test.py
```

### Configuration

Export the variables in your shell, or copy [.env.example](.env.example) to
`.env` and run `uv run --locked --env-file .env python -m agent_memory`.

| Variable | Local default | Use |
| --- | --- | --- |
| `AGENT_MEMORY_HOST` | `127.0.0.1` | Address to listen on. Use `0.0.0.0` inside the container. |
| `AGENT_MEMORY_PORT` | `8000` | HTTP port. |
| `AGENT_MEMORY_DB` | `./data/memory.db` | SQLite file on local storage. |
| `AGENT_MEMORY_LOG_LEVEL` | `INFO` | Runtime log level. |
| `AGENT_MEMORY_MAX_CONTEXT` | `20` | Default context limit, from 1 to 50. |
| `AGENT_MEMORY_TUNNEL_PORT` | Unset | Alternative local SSH tunnel port accepted in Host and Origin headers. |
| `AGENT_MEMORY_POSTGRES_DSN` | Unset | Enables the PostgreSQL backend, which requires pgvector. |
| `AGENT_MEMORY_MODEL_DIR` | Unset | Loads the local semantic model when using PostgreSQL. |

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

The current Compose setup uses SQLite. Run `docker compose up -d --build` on
the VM to publish the port on `127.0.0.1:8000` and store data in a persistent
volume. Connect from the laptop over an SSH tunnel. Any client that can reach
the endpoint can read and write every project. Keep the endpoint private.
[Security](docs/security.md)

- [VM operations, backup, and restore](docs/operations.md)
- [Codex integration and laptop → VM → laptop walkthrough](docs/integration.md)
- [Example instructions for projects using Agent Memory](docs/consumer-agents.md)
- [PostgreSQL, migration, and semantic memory](docs/semantic.md)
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
