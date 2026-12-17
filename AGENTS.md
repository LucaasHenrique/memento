# Agent Memory

- Check the [progress log](docs/progress.md) before resuming work.
- Phase 6 has been verified locally. Keep SQLite as the default while the
  PostgreSQL rollout is deferred. Before Phase 7, make PostgreSQL the primary
  backend and verify migration and restore on the VM. PostgreSQL requires
  pgvector. The semantic model is optional. [PostgreSQL guide](docs/semantic.md)
- Use Python 3.12 or later and preserve the lockfile. Run `uv sync --locked`,
  `uv run --locked ruff check .`, `uv run --locked ruff format --check .`, and
  `uv run --locked pytest -q`.
- Use temporary databases for SQLite tests and the smoke test. For the PostgreSQL
  suite, install the required extras and point `AGENT_MEMORY_TEST_POSTGRES_DSN`
  at a dedicated test database. Set `AGENT_MEMORY_TEST_MODEL_DIR` to evaluate
  the real model. Record observed results in the [progress log](docs/progress.md).
- Keep persistence, services, and transport separate. Keep the service private
  and follow the [security guidance](docs/security.md).
- Use the [AGENTS.md example](docs/consumer-agents.md) to set up a project that
  uses Agent Memory.
