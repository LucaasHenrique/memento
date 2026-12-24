# Memento progress

## Current status

Memento has completed work through Phase 9 and passed local verification.
The default Compose deployment uses PostgreSQL with pgvector. Native SQLite
and the legacy Compose file still serve memory and checkpoint workflows. The
authenticated HTTPS overlay adds OAuth, project permissions, and a browser
[management dashboard](dashboard.md). The [public HTTPS profile](public.md)
issues OAuth credentials to agent installations through one-use invitations.
Clients with SSH access can use the
[one-command Codex launcher](integration.md#quick-connect-from-a-new-machine).
An existing installation can [switch to Memento while keeping its data](operations.md#upgrade-an-existing-memento-deployment).

PostgreSQL deployment, restore, coordination, and HTTPS authorization passed
in Docker on the Fedora host. On the Oracle Cloud VM, PostgreSQL and Memento
started successfully, and the laptop retrieved the same checkpoint over SSH
after PostgreSQL restarted and the Memento container was recreated. The VM
backup and restore check passed. The laptop → VM → laptop handoff passed
with Codex and OpenCode on a separate 4 GB Oracle Cloud VM. The dashboard
passed the HTTPS and permission checks on that VM with a locally signed test
token. Verification with a live OAuth issuer remains pending.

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

The initial checks ran inside the Flatpak session, which had no Docker socket.
The later Docker verification below used the Fedora host. Direct access from
another machine remains part of VM verification.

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

## PostgreSQL rollout preparation

PostgreSQL 17 with pgvector is the default deployment in Compose. A separate
SQLite configuration reuses the original volume for export or rollback. The
MCP container reads a file-backed application password and connects through
an internal network. Semantic inference is available through a Compose override.

Docker Compose v5.8.1 rendered all three configurations. The local PostgreSQL
test ran the deployment's initialization script, authenticated as the
unprivileged application role, imported a SQLite snapshot through standard
input, read the preserved record over MCP, and restored a PostgreSQL dump
into a separate database. The full suite passed with **53 tests**, including
PostgreSQL and the semantic model. The locked production installation with the
PostgreSQL extra also passed the smoke test on Python 3.12.14.

This first local test ran PostgreSQL and MCP directly. The test below exercises
the actual Compose deployment.

## Docker verification on Fedora

Docker Engine 29.8.0 and Compose v5.5.1 built and ran the SQLite, PostgreSQL,
and optional semantic configurations in an isolated project. The first run
exposed a startup race, so the image now has a health check that makes Compose
wait for the MCP listener. The semantic override mounts the two model files
individually to let the container read them through a private host directory.

An SQLite snapshot with one project, one memory, and two checkpoints was
imported into PostgreSQL with pgvector 0.8.2. MCP returned the original IDs
after the import, after recreating both containers, and after restoring a
PostgreSQL dump into a separate database. The application ran as UID 10001,
MCP was published on host loopback, and PostgreSQL had no published port.
A separate probe accepted loopback and refused direct TCP connections to the
same port on all 26 non-loopback IPv4 addresses on the Fedora host.
Reindexing and hybrid retrieval passed in the optional container. The temporary
Compose containers, networks, and volumes were removed.

The VM deployment and the two-machine Codex handoff remain pending.

## Phase 7 — Distributed collaboration

Added agent registration and heartbeats, project tasks with expiring leases,
task event history, and messages. PostgreSQL migration 2 preserves existing
records and adds the coordination tables. A project-scoped row lock serializes
claims and other coordination writes. State, audit events, and idempotent
responses share one transaction. A stale lease cannot renew, release, or finish
a reclaimed task. [Coordination contracts](collaboration.md)

Locked dependency sync, Ruff lint and formatting, and **60 tests** passed locally
with PostgreSQL and the semantic model. The tests verified migration from the
previous schema, simultaneous claims with one winner, renewal, expiry and
reassignment, stale leases, terminal states, retries, pagination, message
scoping, and the MCP interface.

A separate Docker Compose test on Fedora started PostgreSQL with the application
role, raced two independent MCP clients, recorded a message, and recreated the
application container. The completed task and the event timeline persisted.
The test used synthetic data and its temporary containers, volumes, and network
were removed.

## Phase 8 — Multi-user security and remote access

Added an optional HTTPS deployment with MCP OAuth protected resource metadata
and local JWKS validation for resource-bound RS256 access tokens. PostgreSQL
migration 3 adds project roles, authorization auditing, and memory retention.
The authenticated issuer and subject determine the author and collaboration
label. A local operator manages grants and revocation. Project admins can
export records, delete memories, preview or apply retention batches, and
consult metrics. [Authentication and administration](authentication.md)

The full suite passed with **66 tests** using PostgreSQL and the local model.
HTTPS tests covered the resource metadata challenge, token issuer, audience,
expiry and key rotation, project permissions, derived authorship, revocation,
retention, exports, deletion, metrics, Host and Origin checks, request size,
and rate limiting. Ruff lint, formatting, and locked dependency checks passed.

Docker Engine 29.8.0 on Fedora ran the secure Compose overlay with a synthetic
certificate and signed access token. The test verified a successful authorized
write and export, rejected access after revocation with the original token, and
removed the temporary containers, network, and volume. The test used a local
signing key and validated the resource server side of OAuth. Client registration,
token issuance by a live issuer, and the VM rollout require separate verification.

## Quick connection for private clients

Added a standalone SSH launcher for Codex CLI. A new client can run the
launcher after setting up SSH access to the hub. The launcher opens a local
forward, passes the MCP URL to Codex for the session, and closes the forward
on exit. The helper uses a loopback listener.

Verified on Fedora with a temporary OpenSSH server, a temporary Memento
database, the real Codex configuration command, and the official MCP smoke
client. The test passed memory and checkpoint calls over the tunnel, verified
the MCP URL presented to Codex, confirmed tunnel cleanup, and rejected an
occupied port. Verification with the user's VM is pending.

## Rename to Memento

Renamed the Python package and command, MCP server and Codex entry, Compose
application service, client launcher, and documentation. Memento accepts the
former environment variable names and OAuth scope during migration. Existing
Compose volume identifiers and PostgreSQL database, role, and migration
identifiers preserve the same storage.

All **67 tests** and the smoke test passed. Codex recognized the new MCP entry.
A Docker test started a service under the former name with the former
environment variables, then started Memento under the same Compose project.
PostgreSQL reopened the original volume, and MCP returned the same memory and
checkpoint IDs under the new server name. Temporary resources were removed.

## Phase 9 — Management interface

Added a dashboard to the authenticated HTTPS deployment. It lists authorized
projects and shows a timeline, memories, checkpoints, tasks, and recent agent
heartbeats. The server applies project roles to every data request. Project
admins can inspect metrics, export paginated JSON, and delete memories with
explicit confirmation. The browser uses an issuer-provided token and keeps it
in page memory. The dashboard uses the existing PostgreSQL schema.
[Dashboard setup and controls](dashboard.md)

Locked dependency sync, Ruff lint and formatting, and the SQLite smoke test
passed. The default suite passed **53 tests** with **16 skipped**. With an
isolated PostgreSQL container running pgvector 0.8.2 and the verified semantic
model, **69 tests** passed. HTTPS tests used synthetic tokens and checked
project isolation, permission checks, revocation, filtered and paginated reads,
message visibility, recent and stale heartbeats, export, and confirmed deletion.
Firefox 155 verified sign-in, reader and admin controls, a mobile-width layout,
literal search, text rendering, agent presence, export, cancellation and
confirmation of a deletion, and sign-out. The built wheel includes the dashboard
assets.

## Oracle Cloud VM validation

The user built and started the default PostgreSQL Compose stack on the VM.
Both containers reported healthy and Memento was published at
`127.0.0.1:8000`. The MCP smoke test created project
`smoke-2b9cf9b11e4a4a4ea8b54de2e08c3c36`. From the laptop,
`--verify-project` retrieved its checkpoint through the SSH tunnel. The user
reported that the same check passed again after restarting PostgreSQL and
recreating the Memento container.

The user created a PostgreSQL dump and restored it into a separate database
on the VM. SQL queries returned matching checkpoint IDs (1 and 2), summaries,
and next steps for the smoke project in both databases. Memento continued
to use the original database.

### Codex and OpenCode handoff

Codex on the laptop connected over SSH to Memento on the 4 GB VM. OpenCode
on that VM connected over loopback. Both sessions used the project
`handoff-oracle-01` and started from Git commit
`b2b6620ad594e074f58394f2e4e6d436a98275b1` on `main`.

Codex saved the decision and checkpoint 1. OpenCode retrieved both, checked
the Git state, created `handoff.txt`, and saved checkpoint 2 as `vm` with
`dirty_worktree: true`. A fresh Codex session on the laptop retrieved
checkpoint 2 and confirmed that its own checkout was clean. The file stayed
in the VM checkout.

### HTTPS dashboard on the VM

The user enabled the secure Compose overlay on the 4 GB VM and opened the
dashboard through the SSH tunnel. The dashboard accepted a short-lived RS256
test token signed locally. The laptop received HTTP 200 from the dashboard
with curl configured to trust the mkcert CA. The browser displayed a certificate
warning on the initial visit.

A reader grant exposed the disposable `painel-validacao` project and its
test memory. After granting admin access, the dashboard exported memory 2 as
JSON. The user confirmed that cancelling deletion preserved the memory,
confirming deletion removed it, and revoking the grant blocked subsequent
access. Live OAuth token issuance remains unverified.

## Headscale device access

Added a Compose overlay for private Streamable HTTP on the hub's tailnet IPv4
address. The application stays on loopback and PostgreSQL keeps its existing
volume. The `tailnet` service detects the assigned address, opens the socket
on `tailscale0` as an unprivileged user, and passes the listener to HAProxy.
The proxy validates Host and Origin before forwarding requests. Docker's
restart policy starts the stack after a reboot, and the `tailnet` service waits
for the Tailscale address to become available.
[Setup and device approval](headscale.md)

Ruff, the SQLite smoke test, and the full **80-test** suite with pgvector 0.8.2
and the semantic model passed. A disposable Compose deployment with
Headscale 0.29.8 and kernel-mode Tailscale clients verified MCP initialization,
tool discovery, a PostgreSQL round trip, Host and Origin rejections,
proxy restart, and device revocation. The proxy waited without a listener
when Compose started first and opened the endpoint automatically when
Tailscale assigned the address. A request routed to the tailnet address
through a second interface could not reach MCP. The Oracle VM deployment
and reboot remain pending.

### Headscale and Memento on one VM

The single-VM Compose overlay starts the Headscale controller on HTTPS 443
and gives the hub's Tailscale client and MCP proxy a shared, isolated Docker
network namespace. The Headscale database and Tailscale identity persist
in dedicated volumes. The proxy uses Docker DNS to reach Memento as its
container address changes.

An isolated deployment ran all five services in the same Compose project.
A test certificate verified HTTPS control and enrollment, and an approved
device saved and read a PostgreSQL-backed memory over the tailnet. Traffic
routed to the tailnet address through the Docker uplink was denied. The
proxy recovered after Memento was recreated and retained the same private
endpoint after the hub's Tailscale client restarted. The external-controller
overlay also passed its end-to-end test. All **80 tests** and the SQLite
smoke test passed.

Public certificate issuance and deployment on the Oracle VM remain pending.

## Public HTTPS with device invitations

Added a separate Compose overlay that terminates TLS on port 443 and keeps
PostgreSQL on the internal Docker network. The admin panel issues one-use
invitations with project roles and revokes individual installations. Agents
register as OAuth public clients and redeem invitations in a browser using
the authorization-code flow with S256 PKCE. PostgreSQL migration 4 stores
enrollments, invitations, and credentials. Tokens and invitation codes are
stored as hashes. [Deployment and client setup](public.md)

The full suite passed with **84 tests** using PostgreSQL with pgvector and the
semantic model. The tests verified project permissions, concurrent redemption,
expiry, token rotation, replay handling, and independent revocation. Ruff
and the SQLite smoke test passed. A disposable Compose deployment accepted an
authenticated MCP write over HTTPS and returned the same memory after the
Memento container was recreated. Codex CLI 0.180.0 and OpenCode CLI 2.6.7
both completed native OAuth login with separate invitations and appeared in
the device panel.

The public VM started with a trusted Let's Encrypt certificate. An external
request to MCP returned HTTP 401 and advertised OAuth discovery. Browser form
submission exposed a referrer policy that caused same-origin POSTs to send
`Origin: null`. The page policy now preserves the origin on same-origin
submissions. All **84 tests** and the SQLite smoke test passed again. The
origin checks reject missing, null, and foreign origins on protected forms.
Firefox 155 reproduced the original rejection and verified sign-in, invitation
creation, enrollment and the OAuth callback, device revocation, and sign-out
with the corrected build. The fix still needs to be deployed on the public VM.

### Invitation project scopes

The public device panel offers **Specific projects** and **All projects**.
The specific-project option lists existing projects and accepts new slugs and
individual roles. A role for all projects applies to projects created after
enrollment. PostgreSQL migration 5 preserves existing invitation and
installation permissions. The server checks the global role for project
listing and tool authorization in the public profile.

All **86 tests** passed with PostgreSQL, pgvector, and the verified semantic
model. The tests covered a version 4 database, projects added after
enrollment, role enforcement, and revocation. The SQLite smoke test, Ruff,
and the lockfile check passed. Firefox 155 submitted invitations for both
scopes against a disposable HTTPS deployment.

### Device panel layout

The device panel places invitation creation alongside active installations and
pending invitations on wide screens and stacks the sections on narrow screens.
The invitation result shows the granted scope beside a copy action. Sign-in
and enrollment use the same typography and form controls.

Firefox 155 verified the layout at 1440 and 390 pixels and exercised sign-in,
both invitation scopes, clipboard feedback, and revocation. All **86 tests**
passed with PostgreSQL and the semantic model. The SQLite smoke test and Ruff
passed, and the built wheel includes the panel stylesheet and copy script.
