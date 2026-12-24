#!/usr/bin/env bash
# Runs the delivered unit tests; exit 0 iff all pass.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
exec python3 -B -m unittest discover -s tests -p '*_test.py' -v
