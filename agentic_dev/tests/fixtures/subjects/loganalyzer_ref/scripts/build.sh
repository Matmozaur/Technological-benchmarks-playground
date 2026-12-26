#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
python3 -I -c 'import ast; ast.parse(open("loganalyzer.py", "rb").read())'
