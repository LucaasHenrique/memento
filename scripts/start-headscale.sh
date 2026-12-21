#!/bin/sh
set -eu

cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
case "$#:${1:-}" in
    0:) set -- --build ;;
    1:--reuse-image) set -- ;;
    *) printf 'Usage: %s [--reuse-image]\n' "$0" >&2; exit 1 ;;
esac
exec docker --host unix:///var/run/docker.sock compose -f compose.yaml -f compose.headscale.yaml \
    up -d --wait "$@"
