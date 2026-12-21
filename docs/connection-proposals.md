# Device connection proposals

## Goal

A self-hosted operator installs the hub once. Each new notebook or VM generates
its own credential and receives one approval. The owner then opens Codex or
OpenCode as usual, and the agent starts its Memento connection automatically.
The owner can revoke a device independently of the other devices.

The current deployment already supports MCP over SSH. The Codex launcher
creates the tunnel and closes it when Codex exits. The Codex → OpenCode → Codex
handoff was verified on Oracle Cloud. The designs below describe proposed
onboarding and connection features.
[Codex launcher](../scripts/connect-codex.sh) · [Handoff results](progress.md#codex-and-opencode-handoff)

## Proposal 1 — Device SSH keys and an automatic MCP connector

This proposal reuses the VM's existing SSH entry point and the current
PostgreSQL Compose deployment. Memento listens on
the VM's loopback interface, and PostgreSQL stays on the internal Compose
network. The owner keeps using their administrative SSH account.
[Current security model](security.md)

```mermaid
flowchart LR
    Admin["Administrator's notebook"] -->|"Administrative SSH"| Registry["Approve or revoke device keys"]
    Registry --> SSH["OpenSSH on the VM"]
    Agent["Codex or OpenCode"] -->|"Local MCP over stdio"| Connector["Memento connector"]
    Connector -->|"SSH tunnel using the device key"| SSH
    SSH -->|"127.0.0.1:8000/mcp"| Memento["Memento"]
    Memento --> PostgreSQL["PostgreSQL"]
```

### Operator and device setup

| Component | Responsibility |
| --- | --- |
| Hub installer | Creates the PostgreSQL password files on initial setup, starts Compose, waits for application health, and installs the restricted SSH account. It reuses existing credentials and storage on reruns. It validates any SSH configuration change before reloading it. |
| Device registry | Approves, lists, and revokes device keys. It records the device label, public key fingerprint, approval time, and revocation state. Updates are atomic. Repeating an approval for an active key returns the existing registration. |
| Local connector | Generates the device key, stores its private key and trusted hub profile, verifies the hub's SSH host key, and manages the tunnel lifecycle. |
| Agent configuration | Registers the connector as a local MCP server for the selected agents. Codex and OpenCode can launch a local process using MCP over stdio. |

The installer can reuse the existing deployment and launcher. The agent
integration can use the clients' configuration mechanisms and preserve
existing MCP entries. [VM operations](operations.md) ·
[Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli#stdio-servers) ·
[OpenCode local MCP servers](https://opencode.ai/docs/mcp-servers/#local)

### How approval works

1. **Export the trusted hub profile.** The owner shares the hub address, SSH
   port, restricted username, and public SSH host key with the new machine
   through a trusted channel. The connector pins that host key so it can verify
   the VM before using the device key.
   [OpenSSH host key verification](https://man.openbsd.org/ssh_config.5#StrictHostKeyChecking)
2. **Create a device request.** The connector generates an Ed25519 key pair on
   the new machine and stores the private key in the local user's protected
   configuration directory. It exports a request with the hub identifier,
   device label, and public key, and displays the public key's fingerprint.
   [OpenSSH key generation](https://man.openbsd.org/ssh-keygen.1)
3. **Approve from a trusted machine.** The owner imports the request, confirms
   the hub identifier, and compares the fingerprint computed from the request
   with the one displayed by the new device. The owner uses their existing
   administrative SSH connection to add the public key to the restricted
   account's authorization list. OpenSSH verifies possession of the approved
   private key when the device connects.
   [OpenSSH authorized keys](https://man.openbsd.org/sshd.8#AUTHORIZED_KEYS_FILE_FORMAT)
4. **Verify and enable the agent connection.** The connector opens a tunnel,
   initializes an MCP session, and configures Codex or OpenCode after the
   check passes. Once configured, the agent launches the connector on demand.
   [MCP transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

The first version can transfer the request as a file or copied text. A QR code
can encode the same public request for an administrator to scan. A QR code
containing only a short code would require both devices to reach a service
that matches the code to the request. Such a service would need expiring,
single-use requests and an authenticated approval step.
[Security of cross-device flows](https://www.rfc-editor.org/info/rfc10027/)

### SSH permissions and the daily connection

- The dedicated SSH account accepts public key authentication and allows local
  forwarding only to `127.0.0.1:8000`. An account-specific SSH configuration can
  use `MaxSessions 0` to block shell and SFTP sessions, `AllowTcpForwarding local`
  and `PermitOpen` to restrict the destination, and disable agent, X11, and
  server-side Unix socket forwarding. Administrative access uses the operator's
  own account. [OpenSSH server configuration](https://man.openbsd.org/sshd_config.5#MaxSessions)
- On Linux and macOS, the connector can ask OpenSSH to forward a Unix socket in
  a directory owned by the local user to the MCP listener on the hub. The HTTP
  requests retain the hub's accepted loopback authority. The owner-only local
  socket avoids a TCP listener on the client and avoids conflicts with a local
  service on port 8000. [OpenSSH forwarding](https://man.openbsd.org/ssh.1#L~3)
- The connector presents MCP over stdio to the agent and uses Streamable HTTP
  over the tunnel upstream. The first version forwards `tools/list` and
  `tools/call`, including advertised schemas, structured results, and errors.
  The connector negotiates MCP on each side, writes diagnostics to stderr,
  and closes the tunnel when the agent exits.
  [MCP transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- Revocation removes the key from the authorization list, so subsequent
  authentication attempts fail. Immediate revocation also requires closing
  the device's active tunnel. With a shared tunnel account, an initial
  implementation can close the account's tunnels and let still-approved
  devices reconnect. Per-device session tracking would allow selective
  termination.
- A device approved for the current private MCP deployment can access the whole
  hub. Per-project permissions use Memento's authenticated mode.
  [Project authorization](authentication.md#assign-project-permissions)

### Prototype acceptance

On a clean client, generate a request and verify that the device is refused
before approval. Approve it from the administrator's notebook, then open Codex
and OpenCode and complete a handoff. Check that the connector rejects an
unexpected SSH host key, that the device account is limited to the MCP port,
and that shell and SFTP attempts are refused. Revoke the device, close its
active tunnel, and verify that it cannot reconnect. Repeat setup on an existing
installation and check that its credentials, database volume, and agent
configuration are preserved.

## Proposal 2 — HTTPS with a client certificate per device

A connector on the new machine generates a private key and a certificate
signing request. The request carries the public key and can be submitted for
approval by file or QR. After approval, a client certificate authority signs
an individual certificate. The device stores the certificate alongside the
private key it generated.

A reachable HTTPS gateway, such as Caddy, requires and verifies client
certificates before forwarding requests to Memento. The device presents its
certificate and proves possession of its private key during the TLS
handshake. An MCP client that can present the certificate can connect directly.
A local connector can provide the same access for clients that need an
adapter. The certificate lifecycle needs issuance, renewal, expiry, and
revocation, including a rule for existing connections. The integration must
also preserve the HTTPS and Host checks if it uses Memento's authenticated
mode. [Caddy client certificate verification](https://caddyserver.com/docs/caddyfile/directives/tls#client_auth) ·
[Mutual TLS proof of possession](https://www.rfc-editor.org/rfc/rfc8705.html#section-1.2)

This option provides an HTTPS entry point for devices that can reach the hub.
The gateway controls access and the database remains on the private network.

## Proposal 3 — HTTPS with signed requests

Preferred candidate for the next prototype. Each enrolled device signs its MCP
requests with a private key generated and stored on that device. The hub uses
the approved public key to verify each request. HTTPS protects the traffic in
transit, and the database stays on the internal network.
[HTTP Message Signatures](https://www.rfc-editor.org/rfc/rfc9421.html#section-7.1.2)

### Enrollment and daily use

1. The user installs the connector and supplies the hub's HTTPS URL. The
   connector generates a device key pair in the local user's protected
   configuration directory and exports a request containing the hub address,
   device label, and public key. A QR can encode that same request.
2. The owner imports the request in the hub's administrative command and
   compares its public key fingerprint with the one displayed by the device.
   Approval registers the key and returns its identifier. The same command
   can list devices and revoke their keys.
3. The connector checks the approved key by initializing MCP and then
   configures Codex or OpenCode to launch it over `stdio`. On subsequent
   sessions, it forwards MCP over HTTPS and signs each outbound request.
   [MCP transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

### Verification at the hub

Use an established implementation of RFC 9421. Define a signing profile that
covers the HTTP method and target URI, includes a signed `Content-Digest` when
a body is present, and requires a key identifier, creation time, expiry time,
and an unpredictable nonce. The verifier checks the digest against the bytes
it receives and rejects reused nonces through an atomic check shared across
server workers. A reverse proxy must preserve the signed request components
up to the point of verification.
[Signature coverage and replay protection](https://www.rfc-editor.org/rfc/rfc9421.html#section-7.2) ·
[Content-Digest](https://www.rfc-editor.org/rfc/rfc9530.html#section-2)

The verified key maps to the device's registered identity. Authentication
precedes MCP dispatch, and project permissions use the server's existing
authorization rules. Revocation rejects subsequent requests from that key.
The prototype needs to verify that a newly approved device works in Codex and
OpenCode, that unsigned, altered, expired, repeated, and revoked requests are
rejected, and that the device cannot access a project outside its grants.
[Project authorization](authentication.md#assign-project-permissions)

## Proposal 4 — Private device access with Headscale

The Compose overlay implements this flow with an automatically configured
interface-bound HTTP proxy. [Headscale setup and device approval](headscale.md)

Headscale is a self-hosted control server for Tailscale clients. It registers
devices, distributes peer configuration, and applies the tailnet policy. The
Memento hub and each agent machine join that tailnet as devices. The owner
approves a new device in Headscale and grants it access to the MCP listener.
Approved agents use Memento's Streamable HTTP endpoint directly over the
private network.
[Headscale overview](https://headscale.net/stable/) ·
[Device registration](https://headscale.net/stable/ref/registration/)

### Deployment architecture

Run Headscale, Memento and PostgreSQL on the same VM. Give Headscale a
reachable HTTPS URL such as `https://headscale.example.com`. The hub's
Tailscale client and MCP proxy share an isolated Docker network namespace.
The proxy listens on TCP 8000 on the hub's tailnet address. The external
controller overlay can use a Headscale installation on another machine.
[Single-VM setup](headscale.md) ·
[Controller requirements](https://headscale.net/stable/setup/requirements/)

```mermaid
flowchart LR
    Admin["Hub owner"] -->|"Approve devices and set grants"| Control

    subgraph Device["Notebook or worker VM"]
        Agent["Codex or OpenCode"] --> Client["Tailscale client"]
    end

    subgraph Hub["Single host VM"]
        Control["Headscale controller<br/>Public HTTPS 443"]
        subgraph Tailnet["Isolated Docker network namespace"]
            Peer["Hub Tailscale client"] -->|"Tailnet TCP 8000"| Proxy["MCP proxy"]
        end
        Proxy -->|"Internal Docker bridge"| MCP["Memento"]
        MCP -->|"Internal Compose network"| DB["PostgreSQL"]
    end

    Client -.->|"Registration and peer updates"| Control
    Peer -.->|"Registration and peer updates"| Control
    Client ---|"Direct WireGuard path when available"| Peer
    Client ---|"Encrypted fallback"| Relay["DERP relay"]
    Relay ---|"Encrypted fallback"| Peer
```

The controller coordinates enrollment and network policy. MCP traffic flows
over WireGuard between the device and the hub. A DERP relay can carry
encrypted packets when a direct path is unavailable. Headscale can provide its
own DERP relay. For an operator-managed relay setup, explicitly configure the
relay map and verify that clients use the intended relay.
[Connection types](https://tailscale.com/docs/reference/connection-types) ·
[Headscale DERP configuration](https://headscale.net/stable/ref/derp/)

### Approve a new machine

The owner creates a Headscale user for node registration and configures the
tailnet policy before enrolling clients. For the personal-use prototype, use
`tag:memento-hub` for the hub and `tag:memento-client` for machines expressly
allowed to use MCP. The operator owns both tags. The policy starts with a
single grant for the MCP listener. An omitted grants or ACL section can result
in unrestricted access across the tailnet.
[Headscale policy](https://headscale.net/stable/ref/policy/) ·
[Grant syntax](https://tailscale.com/docs/reference/syntax/grants)

```json
{
  "tagOwners": {
    "tag:memento-hub": ["owner@"],
    "tag:memento-client": ["owner@"]
  },
  "grants": [
    {
      "src": ["tag:memento-client"],
      "dst": ["tag:memento-hub"],
      "ip": ["tcp:8000"]
    }
  ]
}
```

1. **Enroll the hub.** Use the Tailscale client in the single-VM Compose
   stack, point it at the Headscale URL, and request `tag:memento-hub`.
   Complete the administrative registration used for other nodes.
2. **Request access from the new machine.** Install the Tailscale client and
   start registration, requesting the permitted client tag. The client
   displays a registration URL that identifies this request. Share it
   privately with the owner.

   ```sh
   sudo tailscale up --login-server=https://control.example.com \
     --advertise-tags=tag:memento-client
   ```

3. **Approve the pending request.** The owner checks the request with the
   person setting up the device and uses its Auth ID once on the Headscale
   controller. Use a trusted channel to exchange the Auth ID and keep it out
   of shared logs. For the stable CLI documented in the registration guide,
   the approval is:

   ```sh
   docker compose exec headscale headscale auth register --user owner --auth-id "$AUTH_ID"
   docker compose exec headscale headscale nodes list
   ```

4. **Configure the agent once.** Confirm the enrolled node and its tag. Point
   Codex or OpenCode to the hub's tailnet address and MCP path, for example
   `http://100.64.0.10:8000/mcp` or `http://memento-hub.tailnet.example.com:8000/mcp`.
   Substitute the actual tailnet IP or configured private DNS name. The
   agent uses this address whenever its Tailscale client is connected.
5. **Revoke when needed.** Remove the specific node from Headscale using its
   recorded ID. For a device that should keep access to other tailnet
   resources, adjust its MCP grant or tag instead. Test new access and
   already-open MCP sessions after the change propagates.
   [Headscale administration and API](https://headscale.net/stable/ref/api/)

```mermaid
sequenceDiagram
    actor Owner as Hub owner
    participant Device as New device with Tailscale
    participant Control as Headscale
    participant Hub as Memento HTTP endpoint

    Device->>Control: Request registration with MCP client tag
    Control-->>Device: Return registration URL and Auth ID
    Note over Device,Hub: Device is pending and cannot reach MCP
    Device-->>Owner: Share request over a trusted channel
    Owner->>Control: Approve Auth ID for the intended node
    Control-->>Device: Complete enrollment and distribute policy
    Device->>Hub: Initialize MCP over HTTP inside WireGuard
    Hub-->>Device: Return the MCP tool catalog
    Owner->>Control: Remove the node or withdraw its MCP grant
    Control-->>Hub: Distribute the updated peer configuration or policy
    Device->>Hub: Attempt a new MCP connection
    Note over Device,Hub: Expected result after propagation is blocked access
```

For unattended workers, the owner can provision nodes with a short-lived,
single-use pre-authentication key and a preassigned tag. Manual registration
is the initial path for a person approving one new machine at a time. A QR in
a future Memento setup flow could transfer the registration request to the
owner for that same approval. [Headscale registration methods](https://headscale.net/stable/ref/registration/)

### What the Memento integration needs

- Expose TCP port 8000 on the hub's assigned tailnet IP. Compose keeps the
  application's host port on loopback. A non-root HTTP proxy opens its
  listener on `tailscale0` in the Tailscale container's network namespace
  and forwards to Memento through Docker's bridge.
- Validate Host and Origin against the exact private IP or DNS name and port
  before forwarding. Agents use Streamable HTTP directly, and WireGuard
  encrypts the traffic between approved devices.
  [MCP transport requirements](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- Headscale grants access to a network destination. In the current private
  deployment, a device with that grant can read and write every Memento
  project. For users who need project-specific access, use Memento's
  authenticated HTTPS mode over the tailnet as a separate configuration.
  Use that mode's configured TLS certificate and exact resource authority.
  [Project authorization](authentication.md)
- Keep the first prototype compatible with the clients' remote MCP
  configuration. An installer can fill in the private MCP URL and check
  readiness. Headscale remains the source of device approvals.
  [Codex remote MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli#streamable-http-servers) ·
  [OpenCode remote MCP](https://opencode.ai/docs/mcp-servers/#remote)

### Prototype acceptance

- Confirm that a pending device and a registered device without the MCP grant
  are refused. After approval, list tools and read a checkpoint from both
  Codex and OpenCode.
- Confirm that the MCP port is unreachable through the VM's public address
  and that a non-tailnet interface cannot route traffic to the published
  port. Verify that Memento rejects mismatched host and origin values and
  that PostgreSQL and unrelated host services stay unreachable under the
  MCP grant.
- Check a direct connection and a relayed connection. Revoke one device,
  verify that a second approved device still connects, and record how
  revocation affects new and existing connections.

## Related option — OAuth Device Authorization

An authorization server can provide a short-lived code and a verification URL
that the client displays as a QR. The user checks the code, signs in on a
second device, and approves the request. The client then obtains a token that
it can present to the MCP resource server.

To require proof of the enrolled device's key during subsequent access, the
token and its use must be bound to that key, for example through mTLS-bound
tokens or DPoP. This option depends on issuer and client support. Memento's
current HTTPS mode verifies JWT bearer tokens and applies project roles.
[OAuth Device Authorization](https://www.rfc-editor.org/rfc/rfc8628.html#section-3.3.1) ·
[DPoP](https://www.rfc-editor.org/rfc/rfc9449.html) ·
[Memento authentication](authentication.md)
