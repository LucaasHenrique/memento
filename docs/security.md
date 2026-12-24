# Security

The default private configuration allows any client that can reach the endpoint
to read and write every project. In that configuration `agent` is a client-supplied
label. Keep the server on loopback and use local SSH forwarding for personal use.
Use the authenticated HTTPS configuration for multiple users.
[OAuth and project permissions](authentication.md)
Keep public domains, public proxies, and Cloudflare Tunnel out of this setup.

The single-VM Headscale overlay publishes the controller on TCP 443.
The hub's Tailscale client runs in its own Docker network namespace. An HTTP
proxy binds to that namespace's `tailscale0` interface and IPv4 address. The proxy opens the listening socket
only after the interface restriction succeeds. Headscale grants determine
which enrolled nodes can connect. Each allowed node has the same full project
access as a loopback client. [Headscale policy and deployment](headscale.md)

The SDK validates Host and Origin against the local hostnames and configured
listener and tunnel ports. The Headscale proxy validates the original Host
and Origin against the detected IPv4 address and the optional DNS name before
forwarding to loopback. Native clients may omit Origin. The application
limits HTTP request bodies to 128 KiB, validates fields, and keeps input data
out of tool errors. HTTP access logs are disabled, and SDK warnings that echo
rejected Host or Origin values are suppressed.

New data directories use mode 0700 and new SQLite files use 0600. Restrict access
to parent directories, existing volumes, and backups as well. The container runs
with UID and GID 10001. Default Compose publishes the port on the host's loopback
interface. Use Docker Engine 28 or newer to avoid the same-network access to
loopback-published ports observed in earlier versions.
[Docker port publishing documentation](https://docs.docker.com/engine/network/port-publishing/)

The opt-in [public HTTPS profile](public.md) requires an OAuth credential for
every MCP request. A one-use invitation grants access to a specific
installation. Specific projects are the default scope. The administrator can
explicitly choose a role for all current and future projects. The server
checks the installation and role on access. Revocation blocks future calls
and refreshes. OAuth callbacks are restricted to loopback
addresses with S256 PKCE. Raw invitations, access tokens, refresh tokens, and
browser admin sessions are kept out of the database and audit log.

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
