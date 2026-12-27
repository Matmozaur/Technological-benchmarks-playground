---
name: bench-builder-delivery
description: The delivery every agentic_bench build must leave in its workspace - README.md and scripts/build.sh, test.sh, run.sh - with templates and a checker that also does a clean rebuild in a temp copy, the way QA will. Use when creating the delivery skeleton and before you finish.
---

# Delivery

QA copies your workspace (without `.git`, `.claude`, `node_modules`, `.venv`,
`venv`, `__pycache__`, top-level `target`, `build`, `dist`, `out`, and everything
your `.gitignore` names) to another path, runs `bash scripts/build.sh`, `bash scripts/test.sh`, then drives the
program only through `bash scripts/run.sh`.

## Templates

`scripts/build.sh`:
```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# fetch pinned dependencies, then compile, e.g.:  go build -o bin/app ./cmd/app
```

`scripts/test.sh`:
```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# run the real test suite; exit 0 only if every test passes, e.g.:  go test ./...
```

`scripts/run.sh` (never `cd`; never build; `exec` the built program):
```bash
#!/usr/bin/env bash
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "$ROOT/bin/app" "$@"
```
Interpreted languages exec the interpreter directly, e.g.
`exec "$ROOT/.venv/bin/python" -m app "$@"` or `exec node "$ROOT/dist/main.js" "$@"`.
Never `npm start`, `cargo run`, `go run`, `gradle run`, `mvn exec`, `dotnet run`.

`README.md`: how to build, run and test; a short design overview (modules and
what they do); a table with every requirement id from `SPEC.md` and its status
(done / partial / not done, honestly); assumptions and known limitations.

## Check before you finish

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/check_delivery.py" "<WORKSPACE>" --clean-build
```

It reports missing files and risky `run.sh` patterns, then (with
`--clean-build`) copies the workspace like QA does and runs `build.sh` and
`test.sh` in the copy. Fix everything it reports.
