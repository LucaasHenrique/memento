# Memento

- Check the [progress log](docs/progress.md) before resuming work.
- The default Compose deployment uses PostgreSQL with pgvector. The native
  quick start and the legacy Compose file still support SQLite. Distributed
  coordination requires PostgreSQL. Verify the rollout and restore on the VM
  before using the deployment there. The semantic model is optional.
  [Operations guide](docs/operations.md) · [Collaboration guide](docs/collaboration.md)
- Use Python 3.12 or later and preserve the lockfile. Run `uv sync --locked`,
  `uv run --locked ruff check .`, `uv run --locked ruff format --check .`, and
  `uv run --locked pytest -q`.
- After each implementation, run the relevant checks and commit the changes.
  Use small, focused commits with concise English messages.
- Use temporary databases for SQLite tests and the smoke test. For the full
  suite, set `MEMENTO_TEST_POSTGRES_DSN` to a dedicated PostgreSQL test
  database and `MEMENTO_TEST_MODEL_DIR` to the verified model directory.
  Run `uv run --locked --extra postgres --extra semantic pytest -q` and
  record observed results in the [progress log](docs/progress.md).
- Use the [public HTTPS deployment guide](docs/public.md) for device invitations
  and the [OAuth and HTTPS deployment guide](docs/authentication.md) for multi-user
  access and the [dashboard guide](docs/dashboard.md) for browser access.
  Use synthetic keys, credentials, and records in security tests.
- Keep persistence, services, and transport separate. Default deployment is private.
  Use the authenticated public profile for internet access and follow the
  [security guidance](docs/security.md).
- Use the [AGENTS.md example](docs/consumer-agents.md) to set up a project that
  uses Memento.
