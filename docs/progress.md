# Agent Memory progress

## Current status

Phases 1 through 6 are implemented and verified locally. SQLite remains the
default backend and is used by Compose. PostgreSQL support is available and
requires pgvector. The local semantic model is optional.

Before Phase 7, adopt PostgreSQL as the primary database and verify snapshot
migration, restore, and service access on the VM. Container verification on the
VM and the laptop → VM → laptop Codex test over SSH are pending. Phases 7 through
9 have yet to begin.

## Phase 1 — Setup and persistence

Set up the Python package and uv lockfile with MCP 2.3.0. Added configuration
validation, the first SQLite migration, WAL, foreign keys, repositories, and
idempotent writes. The first write creates the project in the same transaction.
Integer IDs are stable within each table.

On Python 3.14.10, locked dependency sync, lint, formatting, and 10 pytest tests
passed. Coverage included rollback, closed connections, reopening the database,
project isolation, and concurrent writes. pytest warned about fixture loop scope,
which Phase 2 explicitly configured.

## Phase 2 — Services

Added Pydantic contracts for six operations, UTC timestamps, JSON arrays,
literal search by project and category, ID ordering, a 30,000-character JSON
context budget, and ID-based project pagination.

Locked dependency sync, lint, formatting, and 35 tests passed. SQLite's default
search matching distinguishes case outside ASCII. Context and search signal
when more results are available.

## Phase 3 — MCP Streamable HTTP

Exposed six tools with input and output schemas generated from the service
contracts. The MCP SDK 2.3.0 low-level public API keeps arguments at the top
level and allows errors to omit client data. The server uses `/mcp`, stateless
JSON responses, the SDK's Host and Origin checks, and a 128 KiB HTTP body limit.

Lint, formatting, and 38 tests passed. Official clients connected independently
to a real HTTP process with no model credentials. The tests checked restart
persistence, MCP errors, the HTTP size limit, the allowlist, and the absence of
a test secret marker in logs. The standalone smoke test passed against two
successive server processes using one temporary database.

## Phase 4 — Private deployment and backup

Added a multi-stage Dockerfile with digest-pinned images, locked dependencies,
UID 10001, and a volume mounted at `/data`. Docker Compose v5.8.1 rendered the
expected loopback binding and volume. The endpoint passed local Host and Origin
tests while listening on `0.0.0.0` internally.

Lint, formatting, and 40 tests passed on Python 3.14.10. The suite also passed
on Python 3.12.14. The operations test kept an old reader snapshot open,
backed up changes still in the WAL, and restored the record while preserving
the original database. It also tested an existing destination and an invalid
source database.

The local environment had no Docker daemon or Podman. Building and running the
image, checking the runtime user and volume, and testing direct access from
another machine remain part of VM verification.

## Phase 5 — Integration and handoff

Added the README, example project instructions, Codex CLI configuration, and
the manual laptop → VM → laptop walkthrough. The CI workflow runs the project
checks on Python 3.12 and 3.14. The commands were run locally.

- Locked dependency sync, Ruff lint and format checks, and pytest passed.
  At the end of the MVP, 43 tests passed on both Python 3.12.14 and 3.14.10.
- The smoke test passed with two programmatic MCP clients, a temporary database,
  and persistence after restart.
- A local simulation with two temporary Git clones and MCP clients verified
  commit mismatch detection, code synchronization, checkpoint transfers in
  both directions, and a refused connection after server shutdown.
- Codex CLI 0.178.0-alpha.5 recognized the endpoint in `codex mcp list --json`
  with a per-command override.
- The source distribution and wheel built successfully.
- Docker Compose v5.8.1 validated the loopback binding, named volume, and
  alternative tunnel port configuration.

Container build and execution, network isolation, volume persistence on the VM,
and the SSH and Codex walkthrough across two physical machines remain pending.

## Phase 6 — PostgreSQL and semantic memory

Added the PostgreSQL backend with pgvector while retaining SQLite as the default.
The MVP importer preserves IDs, relationships, and idempotency keys. Hybrid search
combines project- and category-scoped rankings, enforces a response budget, and
falls back to text search when inference is unavailable. Reindexing fills missing
embeddings. Extractive summaries reference their source memories.

Local verification used PostgreSQL 17.9 with pgvector 0.8.2. An intentional
foreign-key error in a source copy confirmed that PostgreSQL rolled back the
entire import. The HTTP test used two MCP sessions against PostgreSQL. Ruff lint
and formatting passed. With the default installation on Python 3.12.14, 43 tests
passed, five optional cases were skipped, and the smoke test passed. On Python
3.14.10, the full suite with PostgreSQL and the verified model passed
**48 tests**. On the Portuguese sample, hybrid search returned the expected
result first in 6 of 6 queries, and text search did so in 2 of 6. The verified
model files were kept in `data/model`. [Benchmark timings and memory use](semantic.md#local-results)
