#!/usr/bin/env bash
# Nothing to compile for a single-file Python program; just check the syntax.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
python3 -I -c 'import ast, sys; ast.parse(open("wordfreq.py", "rb").read())'
