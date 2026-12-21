import errno
import fcntl
import os
import re
import socket
import struct
import time
from ipaddress import IPv4Address, IPv4Network

INTERFACE = b"tailscale0"
SIOCGIFADDR = 0x8915
TAILNET = IPv4Network("100.64.0.0/10")
PORT = 8000
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def wait_for_address(listener: socket.socket) -> IPv4Address:
    request = struct.pack("16s24x", INTERFACE)
    print("Waiting for a tailnet IPv4 address on tailscale0.")
    while True:
        try:
            result = fcntl.ioctl(listener, SIOCGIFADDR, request)
        except OSError as exc:
            if exc.errno not in {errno.ENODEV, errno.EADDRNOTAVAIL, errno.ENXIO}:
                raise
        else:
            # The IPv4 bytes follow the interface name, address family and port.
            address = IPv4Address(result[20:24])
            if address in TAILNET:
                return address
        time.sleep(2)


def main() -> None:
    hostname = os.environ.get("MEMENTO_TAILNET_HOSTNAME", "")
    if hostname and (
        len(hostname) > 253
        or not any(char.isalpha() for char in hostname)
        or not all(DNS_LABEL.fullmatch(label) for label in hostname.split("."))
    ):
        raise SystemExit("Set MEMENTO_TAILNET_HOSTNAME to a lowercase DNS name.")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        address = wait_for_address(listener)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # Bind the interface before the address so a failure leaves no listener.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, INTERFACE + b"\0")
        listener.bind((str(address), PORT))
        listener.listen()
        listener.set_inheritable(True)
        os.environ.update(
            TAILNET_LISTENER=str(listener.fileno()),
            TAILNET_ADDRESS=str(address),
            TAILNET_HOSTNAME=hostname or str(address),
            TAILNET_BACKEND=os.environ.get("MEMENTO_TAILNET_BACKEND", "127.0.0.1:8000"),
        )
        print(f"MCP endpoint: http://{address}:{PORT}/mcp")
        os.execvp("haproxy", ["haproxy", "-db", "-f", "/usr/local/etc/haproxy/haproxy.cfg"])


if __name__ == "__main__":
    main()
