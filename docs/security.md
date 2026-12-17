# Security

The default private configuration allows any client that can reach the endpoint
to read and write every project. In that configuration `agent` is a client-supplied
label. Keep the server on loopback and use local SSH forwarding for personal use.
Use the authenticated HTTPS configuration for multiple users.
[OAuth and project permissions](authentication.md)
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

PostgreSQL is attached to a private Compose network. Its database port is
unpublished. The MCP service uses a dedicated application role and reads only
its own password secret. Keep the administrative password, any credential-bearing
DSN, and database dumps private. In HTTPS mode, the issuer and subject identify the actor and the caller needs
a project role for each operation. The server derives collaboration labels for
message access from the same identity. Task leases still govern task transitions. The optional semantic model runs locally. Use the pinned revision and
verify the artifact hashes. [Model setup](semantic.md)
