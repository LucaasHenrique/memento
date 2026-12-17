#!/bin/sh
set -eu

usage() {
    printf '%s\n' \
        'Usage: connect-codex.sh SSH_DESTINATION [CODEX_ARGS...]' \
        'Open a private tunnel to Memento and launch Codex.' \
        'Set MEMENTO_TUNNEL_PORT to an alternative port allowed by the hub.'
}

if [ "$#" -eq 0 ]; then
    usage >&2
    exit 2
fi
if [ "$1" = "--help" ] || [ "$1" = "-h" ]; then
    usage
    exit 0
fi

destination=$1
shift
case "$destination" in
    ""|-*) printf '%s\n' 'Provide an SSH alias or user@host.' >&2; exit 2 ;;
esac

port=${MEMENTO_TUNNEL_PORT:-${AGENT_MEMORY_TUNNEL_PORT:-8000}}
case "$port" in
    0*|*[!0-9]*) printf '%s\n' 'MEMENTO_TUNNEL_PORT must be between 1 and 65535.' >&2; exit 2 ;;
esac
if [ "${#port}" -gt 5 ] || [ "$port" -gt 65535 ]; then
    printf '%s\n' 'MEMENTO_TUNNEL_PORT must be between 1 and 65535.' >&2
    exit 2
fi

for executable in ssh codex; do
    if ! command -v "$executable" >/dev/null 2>&1; then
        printf '%s is required.\n' "$executable" >&2
        exit 1
    fi
done

# OpenSSH appends to the socket path during startup, so use a short directory.
control_dir=$(mktemp -d /tmp/memento.XXXXXX)
control_socket=$control_dir/ssh
cleanup() {
    if [ -S "$control_socket" ]; then
        if ssh -S "$control_socket" -O exit -- "$destination" >/dev/null 2>&1; then
            rm -f "$control_socket"
        fi
    fi
    rmdir "$control_dir" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

ssh -fNT -M -S "$control_socket" \
    -o ExitOnForwardFailure=yes -o ControlPersist=no \
    -L "127.0.0.1:$port:127.0.0.1:8000" -- "$destination"

codex -c "mcp_servers.memento={url=\"http://127.0.0.1:$port/mcp\"}" "$@"
