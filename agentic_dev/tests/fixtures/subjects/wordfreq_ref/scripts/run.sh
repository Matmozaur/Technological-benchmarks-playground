#!/usr/bin/env bash
# Runs wordfreq: forwards arguments, stdin/stdout/stderr and the exit code.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 -I "$DIR/wordfreq.py" "$@"
