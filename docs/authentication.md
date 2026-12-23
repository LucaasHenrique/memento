# Authenticated HTTPS deployment

This profile uses an external OAuth issuer. To issue one-use device
invitations from the Memento admin panel, use the
[public HTTPS profile](public.md).

The secure configuration uses PostgreSQL and runs Memento as an OAuth
resource server. An external authorization server handles login and issues
access tokens. The MCP SDK publishes protected resource metadata and responds
to missing credentials with an OAuth challenge.
[MCP authorization specification](https://modelcontextprotocol.io/specification/latest/basic/authorization)

## Configure the authorization server

- Use the exact HTTPS issuer URL that appears in the token's `iss` claim.
- Register the full HTTPS MCP URL ending in `/mcp` as the resource. The token's
  `aud` claim must include that URL.
- Issue RS256 JWT access tokens with type `at+jwt` or `application/at+jwt`,
  a signing key ID, `sub`, `client_id`, `iat`, and `exp`. The server accepts
  lifetimes up to 15 minutes. Include `memento` in the `scope` string. Existing tokens
  issued with the former `agent-memory` scope are accepted during migration.
- Use a client registration method your MCP client and issuer support. Use
  discovery metadata for the issuer's OAuth endpoints.
- Export the issuer's public signing keys as a JWKS document with an RSA key
  of at least 2,048 bits. Keep private signing keys at the issuer.

If a client uses a pre-issued OAuth access token, provide it through its
supported credential mechanism. Protect it like a password.
For browser access with the same resource audience and project grants, see the
[dashboard guide](dashboard.md).

## Run with TLS

Configure the PostgreSQL passwords as described in the
[operations guide](operations.md). Place the trusted public JWKS in
`data/security/jwks.json` and the matching TLS certificate and private key in
`data/security/tls.pem` and `data/security/tls.key`. Keep their parent directory
private. The Compose container user needs read access to each mounted file.
Set `MEMENTO_OAUTH_ISSUER` and `MEMENTO_OAUTH_RESOURCE` in `.env`,
then start the secure overlay.

```sh
docker compose -f compose.yaml -f compose.secure.yaml up -d --build --wait
```

The overlay retains loopback publishing. Use SSH local forwarding for personal
access, or use a private VPN and bind the published port to the VM's VPN
address for multiple users. Choose a DNS name and port reachable by your clients,
covered by the certificate, and identical to the configured resource URL.
Prefer private access with peer ACLs. Keep OAuth authentication enabled for
any multi-user deployment.

For a native deployment, set the same issuer and resource along with the
PostgreSQL DSN, `MEMENTO_OAUTH_JWKS`, `MEMENTO_TLS_CERT`, and
`MEMENTO_TLS_KEY`. The server terminates TLS directly. In this mode the SDK
and HTTP layer restrict Host and Origin to the resource's authority. Use a
client that trusts the configured certificate chain.

HTTPS request bodies are limited to 128 KiB and ten seconds of body read time.
The authenticated deployment limits HTTP concurrency to 64 and applies a rate
limit per connecting IP. The default is 120 requests per minute, configurable
with `MEMENTO_REQUESTS_PER_MINUTE`. Keep-alive and PostgreSQL statement
timeouts remain in force. Requests behind a shared source IP use the same rate
limit. The service reads the peer address and does not accept forwarded
addresses for this purpose.

## Assign project permissions

An operator with a trusted local database connection can grant, update, or
revoke a subject's project role. The first grant can create the project.
Provide the issuer's exact `sub` value. The command prints the corresponding
agent label that `get_identity` also returns.

```sh
docker compose -f compose.yaml -f compose.secure.yaml exec -T memento \
    python -m memento.manage_access grant springbank user-subject writer
docker compose -f compose.yaml -f compose.secure.yaml exec -T memento \
    python -m memento.manage_access revoke springbank user-subject
```

| Role | Project permissions |
| --- | --- |
| Reader | Read memories, checkpoints, summaries, tasks, and the caller's messages. |
| Writer | Reader permissions plus writes, task transitions, and messages. |
| Admin | Writer permissions plus export, deletion, retention, and metrics. |

MCP derives the agent label from the authenticated issuer and subject. Store
that label as a message recipient and use `get_identity` to discover your own.
Project listings include only projects the caller can access. Revoking a grant
blocks future requests relying on it. Requests already authorized can finish.
Existing labels in records from the private deployment remain historical data.
Finish or allow existing task leases to expire before switching modes.

Authorization decisions and local grant changes are recorded with timestamps,
operation names, project IDs, and hashed principal labels. Audit entries omit
tokens, credentials, and tool payloads. `get_project_metrics` returns aggregate
record counts and authorization decisions for a project.

## Data administration and rotation

- `export_project` exports memories or checkpoints with a cursor. Keep exports
  and database dumps private.
- `delete_memory` requires explicit confirmation and deletes the selected
  project's memory and associated embeddings.
- `set_memory_retention` sets a maximum memory age in days. A null value disables
  the rule. `purge_expired_memories` previews by default, and an administrator
  can apply it in bounded batches. Checkpoints and audit records have separate
  lifecycles and are preserved by memory retention. Old backups may retain
  data until their own backup expiry.
- Back up and restore PostgreSQL into a separate database before cutover.
  Verify project grants and audit records with the restored data. Back up the
  private deployment settings and key material separately under restricted access.
  [Backup and restore](operations.md#postgresql-backup-and-restore)
- Rotate issuer keys by replacing the public JWKS atomically. During overlap
  include the old and new public keys. Remove the old key after its tokens
  expire, or immediately if its credentials must be revoked. For file-backed
  Compose secrets, recreate the application container after replacing the bind
  source so the mount points at the new file.
- Restart or recreate the MCP process when replacing the TLS certificate and key.

- Rotate the PostgreSQL application password with an administrative `psql`
  session and the interactive `\password agent_memory` command. Update the
  application password file, preserve its container read permissions, and
  recreate the MCP container. Rotate the administrative password separately
  and update its corresponding file for recovery and future initialization.
