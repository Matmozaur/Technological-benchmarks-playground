#!/usr/bin/env bash
# Starts the echo server in the foreground on $PORT; stops on SIGTERM.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 -I "$DIR/server.py" "$@"
