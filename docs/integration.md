# Codex CLI integration

## Access from both machines

On the VM, keep the [private service](operations.md) on `127.0.0.1:8000`.
On the laptop, replace `user@vm` with the actual SSH destination and keep the
tunnel open.

```sh
ssh -N -o ExitOnForwardFailure=yes \
    -L 127.0.0.1:8000:127.0.0.1:8000 user@vm
```

If port 8000 is already in use on the laptop, change the first port in the
forwarding specification to 8001 and use `http://127.0.0.1:8001/mcp` in the
laptop client. On the VM, set `AGENT_MEMORY_TUNNEL_PORT=8001` in the service
environment or the Compose `.env` file and apply it with
`docker compose up -d agent-memory`.

On each machine, register the endpoint in Codex. These commands use the default
address.

```sh
codex mcp add agent-memory --url http://127.0.0.1:8000/mcp
codex mcp list
```

Alternatively, add this block to `~/.codex/config.toml`.

```toml
[mcp_servers.agent-memory]
url = "http://127.0.0.1:8000/mcp"
```

Reopen Codex and use `/mcp` to check which tools the session can access.
For other MCP clients, select Streamable HTTP and use the URL reachable from
that machine. [Codex MCP documentation](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

## Laptop → VM → laptop walkthrough

The workflow was simulated locally with MCP clients and temporary Git clones.
The two-machine test with Codex sessions and an SSH tunnel is pending. After
migrating to PostgreSQL, repeat this walkthrough using the same server address
and port. Compare the memory and checkpoint IDs with those recorded in SQLite.
[Migration guide](semantic.md)

1. Clone the same Git repository on both machines and choose a shared test slug.
   Add the [example instructions](consumer-agents.md) to the project's `AGENTS.md`.
2. On the laptop, start a small task on its own branch. Ask Codex to record a
   decision and a checkpoint with the summary, pending work, and next step.
3. If the checkpoint mentions local changes, first verify on the VM that the
   agent reports the difference. Ask it to compare `git status --short`,
   `git branch --show-current`, and `git rev-parse HEAD` with the checkpoint
   before writing any code.
4. Transfer the code through Git with authorization. After committing and
   pushing, record the updated commit hash and the actual file state from the
   laptop. Close that session.
5. On the VM, update the clone and open a new session. Ask it to retrieve the
   project context and checkpoint, compare them with Git, and continue the next
   pending step. Check which decision, branch, commit, and next step it finds.
6. Save another checkpoint on the VM and open a new session on the laptop.
   Confirm that the laptop reads the VM checkpoint. Query a different slug and
   verify that its context is empty.
7. Restart the service and read the checkpoint again. Then close the tunnel and
   open another laptop session. Confirm that the agent reports the outage and
   falls back to local Git and documentation when appropriate. Reopen the tunnel
   and repeat the query.

Record the slugs, commit hashes, decisions, and observed results in the
[progress log](progress.md). The local smoke test verifies that programmatic
clients can share memory in both directions. This walkthrough also checks that
agents can use those tools to resume work against the actual Git checkout.
