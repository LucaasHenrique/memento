# Distributed collaboration

The PostgreSQL deployment exposes task, agent, and messaging tools. The server
applies the schema migration on startup. Existing project IDs, memories, and
checkpoints carry over. Use each project's existing slug so tasks and checkpoints
stay together. [PostgreSQL setup](operations.md)

## Tool contracts

Every write requires `project`, `agent`, and `request_id`. Use the same request
ID and payload to retry after an uncertain result. The server returns the
original response to that retry. Request IDs are scoped to the project, agent,
and operation. Changing the payload with the same key returns a conflict.

| Tool | Other arguments | Result |
| --- | --- | --- |
| `register_agent` | None. The first registration can create a project. | Agent name, registration timestamp, and last-seen timestamp. |
| `heartbeat` | Optionally `task_id` and `lease_id` together. `lease_seconds` can change the renewal duration. | Updated agent and renewed lease when requested. |
| `create_task` | `title`, `description`, and optional `branch`. | Task in `pending` state. |
| `claim_task` | `task_id` and optional `lease_seconds`. | Task and its new `lease_id`. |
| `release_task` | `task_id`, `lease_id`, and optional `note`. | Task returned to `pending`. |
| `complete_task` | `task_id`, `lease_id`, optional `outcome`, and optional `note`. | Task in `completed`, `failed`, or `cancelled` state. The default outcome is `completed`. |
| `list_tasks` | `project` plus optional `status`, `claimable_only`, `cursor`, and `limit`. | Page of tasks in ascending ID order. |
| `send_message` | `recipient`, `message`, and optional `task_id`. | Message event for the registered recipient. |
| `list_task_events` | `project` plus optional `agent`, `task_id`, `cursor`, and `limit`. | Page of transitions and messages in ascending ID order. |

List tools return `next_cursor` when another page is available. Pass it as
`cursor` with the same filters. The default page size is 20, up to 50.
A supplied `agent` label selects the messages sent or received by that label.
Omitting it returns task transitions. Labels are client-supplied in the current
private deployment. [Security](security.md)

## Task and lease lifecycle

1. Register each agent under its own label. Create a task with the expected
   branch and a description of the work.
2. List claimable tasks and claim one before editing. A claim lasts 300 seconds
   by default and accepts durations from 1 to 3,600 seconds. Use the returned
   lease ID for renewals and transitions.
3. Work on the task branch in a separate clone or Git worktree. Keep the lease
   active with a heartbeat before its deadline. An agent-only heartbeat updates
   presence without extending a task lease. Use each new heartbeat with a new
   request ID.
4. Record a memory or save a checkpoint when another agent will need context.
   Release the task to make it available again, or finish it with the appropriate
   outcome. Send work notes through `send_message` when another agent needs them.

An expired task can be reclaimed. It remains `in_progress` until the next claim
records the expiration and grants a new lease. `claimable_only` includes pending
tasks and tasks with expired leases. Every claim gets a new lease ID, even if the
same agent reclaims the task. After expiry or reassignment, the previous lease
cannot renew, release, or finish the task. A replay can return an earlier lease
response whose deadline has passed. Check the returned deadline and make a fresh
claim with a new request ID when the task is available.

The server serializes coordination writes per project with a PostgreSQL row lock.
It reads the database clock after acquiring the lock and commits state, audit
events, and retry data together. Messages are stored as data for agents to read.
Git remains responsible for worktrees, code transfer, and conflict resolution.
[PostgreSQL row locking](https://www.postgresql.org/docs/17/explicit-locking.html#LOCKING-ROWS)

## Local verification

Run the PostgreSQL test suite on a dedicated test database with pgvector.
Point `MEMENTO_TEST_POSTGRES_DSN` at that database before running:

```sh
uv run --locked --extra postgres pytest -q tests/test_postgres.py
```

The suite covers upgrades from the previous schema, concurrent claims, lease
renewal and expiration, stale-owner rejection, release, terminal states,
idempotency, pagination, message scoping, and two MCP clients.
