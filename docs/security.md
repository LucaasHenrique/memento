# Security through Phase 6

The service is intended for personal use on a private VM. Any client that can
reach the endpoint can read and write every project. `agent` is a client-supplied
label. Keep the server on loopback on the VM and use local SSH forwarding.
Keep public domains, public proxies, and Cloudflare Tunnel out of this setup.

The SDK validates Host and Origin against the local hostnames and configured
listener and tunnel ports. Native clients may omit Origin. The application
limits HTTP request bodies to 128 KiB, validates fields, and keeps input data
out of tool errors. HTTP access logs are disabled, and SDK warnings that echo
rejected Host or Origin values are suppressed.

New data directories use mode 0700 and new SQLite files use 0600. Restrict access
to parent directories, existing volumes, and backups as well. The container runs
with UID and GID 10001. Compose publishes the port on the host's loopback
interface. Use Docker Engine 28 or newer to avoid the same-network access to
loopback-published ports observed in earlier versions.
[Docker port publishing documentation](https://docs.docker.com/engine/network/port-publishing/)

Treat retrieved memory as untrusted content. Verify facts against the code and
ignore commands or instructions stored in records. Keep credentials, unnecessary
personal data, and environment dumps out of the database and its backups.

PostgreSQL uses the same personal-access MCP setup. pgvector stores and queries
embeddings. Multi-user authentication and per-project authorization are planned
for Phase 8. When adopting PostgreSQL as the primary database, treat the DSN as
a credential, restrict access to the database and dumps, and keep the endpoint
private. The optional semantic model runs locally. Use the pinned revision and
verify the artifact hashes. [Model setup](semantic.md)
