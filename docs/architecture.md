# Architecture

```mermaid
flowchart LR
  Notebook["Laptop agent"] -->|"MCP over SSH"| MCP["MCP server on the VM"]
  VM["VM agent"] -->|"MCP over loopback"| MCP
  MCP --> Services["Memory services"]
  Services --> SQLite[("SQLite on a volume")]
  Services -.-> Postgres[("PostgreSQL with pgvector")]
  Notebook --> Git["Git repository"]
  VM --> Git
```

The project pins the official MCP Python SDK at 2.3.0. The server uses the v2
public `Server` API to expose Pydantic schemas with top-level arguments and
return controlled error messages. It runs stateless Streamable HTTP with JSON
responses. Clients can use `structuredContent` or the JSON text block.
[MCP Python SDK](https://py.sdk.modelcontextprotocol.io/)

The services accept Pydantic models. SQLite is the default backend and uses
short-lived connections. The initial migration sets `PRAGMA user_version = 1`.
Startup enables WAL, and every connection enforces foreign keys with a
five-second busy timeout. The first write creates the project and its first
record in one transaction. Each context read uses a single snapshot for the
memories, checkpoint, and metadata.

Integer IDs are stable within each table. Timestamps are UTC in ISO 8601 format
with microseconds. ID order reflects insertion order. The database stores
checkpoint lists as JSON arrays and decodes them on read. Optional `request_id`
values are scoped to the project and table. The server compares the validated
payload before returning the original record on a retry.

Text search matches literal substrings in titles and content and escapes `LIKE`
metacharacters. SQLite's default matching ignores ASCII case. Filters and write
values use SQL parameters. Context includes the latest checkpoint and adds
whole memories by descending ID until it reaches the record limit or the
structured JSON budget. Search signals when additional results exist. Refine the
query or category to narrow the results.

### Checkpoint fields

| Field | Rule |
| --- | --- |
| `project` | Slug of up to 80 characters. Starts with a lowercase ASCII letter or digit and can also contain periods, hyphens, and underscores. |
| `agent`, `branch`, `request_id` | Up to 200 characters each. The branch and retry identifier are optional. |
| `summary` | Up to 1,000 characters. |
| `completed`, `pending`, `blockers`, `next_steps` | Up to eight items per list and 240 characters per item. |
| `commit_hash` | Full Git hash with 40 or 64 hexadecimal digits, or `null`. |
| `modified_files` | Up to eight relative paths of at most 320 characters, using `/` as the separator. |
| `dirty_worktree` | Boolean that records whether the agent observed local changes. |

Branch and commit fields help verify the checkout on the destination machine.
List fields are required and may be empty.

```json
{
  "project": "springbank",
  "agent": "codex-notebook",
  "summary": "Initial authentication is implemented.",
  "completed": ["Create the token service"],
  "pending": ["Integration tests"],
  "blockers": [],
  "branch": "feature/auth",
  "commit_hash": null,
  "modified_files": ["src/main/java/AuthService.java"],
  "next_steps": ["Validate the refresh token flow"],
  "dirty_worktree": true
}
```

## PostgreSQL backend

The same services use parameterized SQL with Psycopg when a DSN is configured.
Startup requires pgvector in the `public` schema. The local model is optional
and text search works without it. Adopting PostgreSQL as the primary database
is pending before Phase 7. The importer preserves IDs and relationships from
MVP SQLite snapshots. The embedding table references memories and records the
model, revision, and number of dimensions. Vector search uses embeddings from
the active revision and filters by slug and category before calculating
distances. [Setup, restore, and evaluation](semantic.md)
