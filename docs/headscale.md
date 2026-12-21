# Private device access with Headscale

Run Headscale, Memento, PostgreSQL, and the hub's Tailscale client on a single
Linux VM. Headscale handles device enrollment over public HTTPS. The
Tailscale client runs in its own Docker network namespace with the MCP
proxy. Approved devices use the proxy over the private tailnet. PostgreSQL
stays on the internal Compose network.
[Headscale controller requirements](https://headscale.net/stable/setup/requirements/) ·
[Docker network namespaces](https://docs.docker.com/compose/how-tos/networking/#change-the-network-mode)

Headscale documents potential problems when the controller's machine itself
joins the tailnet. The single-VM overlay gives the hub's client a separate
network namespace. Devices reach the controller at its public HTTPS URL
and the hub's client gets its own `tailscale0` inside Docker.
[Headscale controller placement](https://headscale.net/stable/about/faq/#can-i-use-headscale-and-tailscale-on-the-same-machine)

The example policy is intended for one owner or fully trusted devices. An
approved device can read and write every Memento project. For per-project
permissions, use the [authenticated HTTPS configuration](authentication.md).

## Prepare the VM and hostname

Use a Linux VM with kernel 5.7 or newer, `/dev/net/tun`, Docker Engine 28 or
newer, and Compose. Point a dedicated DNS name such as
`headscale.example.com` to the VM's public IP. The Headscale container uses
TCP port 443 and obtains its own certificate with the Let's Encrypt
TLS-ALPN-01 challenge. Keep MCP and PostgreSQL off the public firewall.
[Headscale TLS](https://headscale.net/stable/ref/tls/#tls-alpn-01) ·
[Linux interface-bound sockets](https://lists.openwall.net/netdev/2020/03/31/103)

If the DNS is managed in Cloudflare, use a DNS-only record for the Headscale
hostname. An existing Cloudflare Tunnel can keep serving your other services.
The Headscale hostname needs a direct route because its control protocol
requires an HTTP POST upgrade. [Headscale reverse-proxy requirements](https://headscale.net/stable/ref/integration/reverse-proxy/#cloudflare)

Set the following in the Memento checkout's `.env`, using your DNS name.
Keep any settings for an existing Memento database or Compose project.

```dotenv
COMPOSE_FILE=compose.yaml:compose.headscale-single-vm.yaml
MEMENTO_HEADSCALE_HOSTNAME=headscale.example.com
```

Create the two [PostgreSQL password files](operations.md#private-postgresql-deployment)
if this is a fresh installation. An existing PostgreSQL deployment keeps its
files and database volume.

## Enroll the hub and start Memento

From the checkout on the VM, bring up the full stack. The proxy waits for the
hub to join the tailnet.

```sh
docker compose up -d --build
docker compose exec headscale headscale users create owner
```

The included [Headscale policy](../deploy/headscale-policy.example.json)
permits devices tagged `tag:memento-client` to reach TCP 8000 on the hub.
The `owner` user can apply both tags. The stack persists Headscale's SQLite
database, private key, and certificate account separately from PostgreSQL.
The bundled controller config uses Tailscale's public DERP map for encrypted
relay fallback when devices cannot connect directly.
[Headscale relay configuration](https://headscale.net/stable/ref/derp/)

Start enrollment for the Tailscale container. Substitute the same HTTPS
control URL in the examples. Use another terminal on the VM to approve the
request once it prints a registration URL.

```sh
docker compose exec tailscale tailscale up \
  --login-server=https://headscale.example.com \
  --advertise-tags=tag:memento-hub --accept-dns=false
```

The registration page shows an Auth ID. On the VM, paste it when the shell
runs `read`. Keep registration IDs within a trusted channel.
[Headscale tagged device registration](https://headscale.net/stable/ref/registration/#web-authentication)

```sh
read -r AUTH_ID
docker compose exec headscale headscale auth register --user owner --auth-id "$AUTH_ID"
unset AUTH_ID
docker compose exec headscale headscale nodes list
docker compose up -d --wait
docker compose logs tailnet
```

The hub's registration persists in the `tailscale-state` volume. The
`tailnet` logs show an address like `http://100.64.0.10:8000/mcp`. The
proxy opens that listener on `tailscale0` and forwards allowed requests to
Memento across Docker's private bridge. Use `http://127.0.0.1:8000/mcp` for
agents running directly on the VM.

## Approve a notebook or worker VM

Install Tailscale on the new machine and start registration against the public
Headscale URL. Request the client tag.

```sh
sudo tailscale up --login-server=https://headscale.example.com \
  --advertise-tags=tag:memento-client
```

Check that the registrant is the person setting up the intended machine.
Use the same Headscale approval command on the VM with this device's own
Auth ID. Confirm its name, address, and `tag:memento-client` in
`headscale nodes list`. Tailscale maintains the device keys locally.
[Headscale tagged device registration](https://headscale.net/stable/ref/registration/#web-authentication)

## Configure the agent once

On an approved machine, use the private MCP URL printed in the `tailnet` logs.
Update the existing configuration if the agent already has a `memento` entry.

```sh
codex mcp add memento --url http://100.64.0.10:8000/mcp
codex mcp list
```

```sh
opencode mcp add memento --global --url http://100.64.0.10:8000/mcp
opencode mcp list
```

Open the agent and ask it to read a known project checkpoint. For everyday use,
keep Tailscale connected and open the agent as usual.
[Codex MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) ·
[OpenCode remote MCP](https://opencode.ai/docs/mcp-servers/#remote)

If you manage a private DNS record for Memento, point it at the tailnet
address and set `MEMENTO_TAILNET_HOSTNAME` to that record in `.env`.
The proxy checks exact Host and Origin values before forwarding. The public
Headscale control URL and the private MCP URL are separate service addresses.

## Verify access and revoke a device

- Confirm that two approved devices can read a shared checkpoint and that a
  registered device without the MCP grant cannot reach TCP 8000.
- From outside the tailnet, check that the VM's public address serves the
  Headscale control endpoint on TCP 443 and refuses TCP 8000 and 5432.
- To remove a device, find its node ID with
  `docker compose exec headscale headscale nodes list` and run
  `docker compose exec headscale headscale nodes delete --identifier NODE_ID`.
  For a device that needs other tailnet access, adjust its tags or grants.
  Recheck new and existing MCP connections after the policy propagates.

## Automatic startup and updates

The containers use Docker's `unless-stopped` policy. After a reboot the
Tailscale container reuses its enrolled identity and the proxy waits for
the private IP. Keep Docker enabled at boot.
[Docker restart policies](https://docs.docker.com/engine/containers/start-containers-automatically/)

Use the regular Compose command for updates from the checkout.

```sh
docker compose up -d --build --wait
```

## Use an existing external controller

For an existing Headscale installation on another machine, keep
`COMPOSE_FILE=compose.yaml:compose.headscale.yaml`. Enroll the Memento VM's
host Tailscale client with `tag:memento-hub`, then start Compose. That overlay
uses the host's `tailscale0` and the same private endpoint and device policy.
