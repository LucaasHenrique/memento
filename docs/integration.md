# Codex CLI integration

## Connect an approved Headscale device

Enroll the device and register the hub's private MCP URL once in Codex or
OpenCode. [Headscale setup and device approval](headscale.md)

## Quick connect from a new machine

Keep the [private service](operations.md) running on the hub VM at
`127.0.0.1:8000`. On a laptop or another VM with OpenSSH, Codex CLI, and SSH
access to the hub, run the launcher from the Memento checkout.

```sh
./scripts/connect-codex.sh user@hub-vm
```

It opens a loopback-only tunnel, starts Codex with this session's MCP
configuration, and closes the tunnel when Codex exits. The MCP endpoint setting
is scoped to that Codex invocation. Use the same project slug across
machines. The launcher supports POSIX shells on Linux, macOS, and WSL.

To use it from a project checkout on a new machine, copy just the launcher
from a trusted copy on the hub and run it using your existing SSH destination.

```sh
scp user@hub-vm:/path/to/memento/scripts/connect-codex.sh .
sh ./connect-codex.sh user@hub-vm
```

Use `/mcp` in Codex to check the connection. To use a different local port,
set `MEMENTO_TUNNEL_PORT` to the same alternative port allowed by the hub.

## Manual setup

On the hub VM itself, Codex can access `127.0.0.1:8000` directly.
On a laptop or another VM, replace `user@vm` with your SSH destination and
keep this tunnel open.

```sh
ssh -N -o ExitOnForwardFailure=yes \
    -L 127.0.0.1:8000:127.0.0.1:8000 user@vm
```

If port 8000 is already in use on the laptop, change the first port in the
forwarding specification to 8001 and use `http://127.0.0.1:8001/mcp` in the
laptop client. On the VM, set `MEMENTO_TUNNEL_PORT=8001` in the service
environment or the Compose `.env` file and apply it with
`docker compose up -d memento`.

On each machine, register the endpoint in Codex. These commands use the default
address.

```sh
codex mcp add memento --url http://127.0.0.1:8000/mcp
codex mcp list
```

Alternatively, add this block to `~/.codex/config.toml`.

```toml
[mcp_servers.memento]
url = "http://127.0.0.1:8000/mcp"
```

For an earlier Codex entry named `agent-memory`, remove that entry after
registering `memento` at the same server URL. The launcher applies the new
name for the session.

Reopen Codex and use `/mcp` to check which tools the session can access.
For other MCP clients, select Streamable HTTP and use the URL reachable from
that machine. [Codex MCP documentation](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

## Authenticated connections

The SSH examples above use the default private endpoint. For multi-user access,
set Codex to the configured HTTPS resource URL and complete the issuer's OAuth
login with a supported client. A project operator must grant your subject a
project role. [Authenticated setup](authentication.md)

## Laptop → VM → laptop walkthrough

The two-machine handoff passed with Codex on the notebook and OpenCode on an
Oracle Cloud VM. Both clients used the same PostgreSQL-backed hub, reached over
SSH from the notebook and over loopback from the VM.
[Handoff results](progress.md#codex-and-opencode-handoff)

When migrating an existing SQLite deployment, use the same server address and
port and compare memory and checkpoint IDs with those recorded before the switch.
[Migration guide](operations.md#migrate-an-existing-compose-sqlite-volume)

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
