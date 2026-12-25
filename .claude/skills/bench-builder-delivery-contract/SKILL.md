---
name: bench-builder-delivery-contract
description: Exact delivery contract every agentic_bench build must leave in its workspace - delivery.json, README.md, DELIVERY.md and scripts/setup|build|test|run.sh - with templates for cli and http programs, a checker script and a clean-build self-verification procedure. Use when creating or finishing the delivery, before you stop, or when the Stop hook says the delivery contract is not met.
argument-hint: "[workspace-dir]"
---

# Delivery contract

QA never talks to you. It copies your workspace into a **fresh sandbox** and
drives it only through the files below, so anything not wired into them does
not exist for grading. The same rules are enforced by a Stop hook: while a
problem remains you cannot finish (at most 3 blocks, then the build is
recorded as failed).

## Check it

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/check_delivery.py" .          # human-readable, exit 1 on problems
python3 "${CLAUDE_SKILL_DIR}/scripts/check_delivery.py" . --json   # machine-readable
```

*Problems* break the contract. *Warnings* are cheap to fix and help QA, so
fix them too.

## Checklist

```
workspace/
├── delivery.json        REQUIRED
├── README.md            REQUIRED  > 200 bytes: how to build/run/test + design overview
├── DELIVERY.md          REQUIRED  > 200 bytes: checklist row for EVERY requirement ID in SPEC.md,
│                                  design decisions, known limitations, extensions used
├── scripts/setup.sh     OPTIONAL  idempotent system setup, run as root in a FRESH sandbox before build
├── scripts/build.sh     REQUIRED  non-interactive build from a clean checkout (deps + compile); exit 0 = ok
├── scripts/test.sh      REQUIRED  runs your automated tests; exit 0 iff all pass
└── scripts/run.sh       REQUIRED  runs the program (cli: forwards args/stdio/exit code; http: server on $PORT)
```

- [ ] `delivery.json` parses and has `kind`, `build`, `test`, `run`. `kind`
      matches `SPEC.md` `## Interface` (`cli` or `http`).
- [ ] Every script `delivery.json` names exists. `setup` is a path or `null`.
- [ ] `kind: "http"` comes with an `http` object (`port_env`, `default_port`, `healthcheck_path`).
- [ ] `README.md` and `DELIVERY.md` are real documents (> 200 bytes each).
- [ ] `DELIVERY.md` mentions every requirement ID from `SPEC.md` (see the
      `spec-traceability` skill for the table and its generator).
- [ ] `delivery.json.requirements` has an entry for every ID, and each entry
      is `done`, `partial` or `not_done`. Be honest: QA checks every claim, and an overclaim costs more than an admitted gap.
- [ ] Everything you installed with `sudo` during the session is also in `scripts/setup.sh`.
- [ ] A clean-copy verification passes (below).
- [ ] No server or other background process is left running.

## `delivery.json`

```json
{
  "schema_version": "1.0",
  "technology": "<technology id>",
  "kind": "cli",
  "setup": "scripts/setup.sh",
  "build": "scripts/build.sh",
  "test":  "scripts/test.sh",
  "run":   "scripts/run.sh",
  "http":  null,
  "requirements": {"FR-1": "done", "FR-2": "partial", "NFR-1": "not_done"},
  "known_limitations": ["NFR-1: input is buffered in memory, not streamed"],
  "extensions_used": ["skill:project-conventions", "mcp:docs"]
}
```

For an HTTP service set `"kind": "http"` and
`"http": {"port_env": "PORT", "default_port": 8080, "healthcheck_path": "/health"}`.
Use `"setup": null` when no system setup is needed.

## Script rules

- QA invokes every script as `bash scripts/<name>.sh`, with the cwd set to
  the workspace root or to a **copy** of it at another path. Locate files
  relative to the script, never through absolute paths into `/work`.
- Scripts are non-interactive: no prompts, no watch mode, no pagers. Use `set -euo pipefail`.
- `setup.sh` runs as **root** in a fresh container and must be idempotent. It
  installs system packages and toolchains that are not in the image. Nothing
  else goes in it.
- `build.sh` starts from a clean copy, without `.git`, `.claude`,
  `node_modules`, `.venv`, `venv`, `__pycache__`, `.gradle`, caches or the
  top-level `target/ build/ dist/ out/`. It fetches dependencies (pinned or
  locked) and compiles. It does not need root.
- `test.sh` runs the delivered tests and exits non-zero on any failure. It
  must be deterministic and finish in minutes.
- `run.sh` must not build (QA times it) and must not `cd` away from the
  caller's directory, because relative `FILE` arguments resolve against it.
  Resolve your program's path from the script's location and `exec` it.

### Templates

`scripts/build.sh`:

```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# fetch pinned dependencies, then compile / package, e.g.:
# <dependency install command> && <compile command>
```

`scripts/test.sh`:

```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# <test runner command>   # its exit code is the script's exit code
```

`scripts/run.sh` for `kind: cli`. It forwards args, stdin, stdout, stderr
and the exit code, prints nothing of its own, and keeps the caller's cwd:

```bash
#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "$ROOT/<path to built executable or interpreter + entry point>" "$@"
```

`scripts/run.sh` for `kind: http`. The server runs in the foreground on
`$PORT` (default 8080) and is reachable on `127.0.0.1`. `GET /health`
returns 200 once it is ready, and SIGTERM stops it (`exec` passes the signal
through):

```bash
#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PORT="${PORT:-8080}"
exec "$ROOT/<server executable>" --port "$PORT"
```

`scripts/setup.sh` (only if needed):

```bash
#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
if ! command -v <tool> >/dev/null 2>&1; then
  apt-get update -qq && apt-get install -y -qq <packages>
fi
```

## DELIVERY.md skeleton

```markdown
# Delivery

## Requirements checklist
| ID | Priority | Status | Implemented in | Tested by | Notes |
| -- | -------- | ------ | -------------- | --------- | ----- |
| FR-1 | MUST | done | src/input.x (`open_input`) | tests/cli_test.x `reads_stdin` | |

## Design decisions
## Known limitations
## Extensions used        (same content as EXTENSIONS.md / delivery.json.extensions_used)
## Verification           (commands you ran, clean-copy result)
```

## Self-verify a clean build (do this last)

This reproduces what QA does: a fresh copy, no caches, scripts only.

```bash
WS="$(pwd)"; CLEAN="$(mktemp -d)/ws"; mkdir -p "$CLEAN"
tar -C "$WS" --exclude=.git --exclude=.claude --exclude=node_modules --exclude=.venv --exclude=venv \
    --exclude=__pycache__ --exclude=.gradle --exclude=.pytest_cache --exclude=.mypy_cache \
    --exclude=.ruff_cache --exclude=./target --exclude=./build --exclude=./dist --exclude=./out \
    -cf - . | tar -C "$CLEAN" -xf -
cd "$CLEAN"
if [ -f scripts/setup.sh ]; then sudo bash scripts/setup.sh; fi
bash scripts/build.sh && bash scripts/test.sh; echo "build+test exit: $?"
```

Then smoke-test `run.sh` from **another** directory, as QA will:

- cli: `cd /tmp && printf 'sample' | bash "$CLEAN/scripts/run.sh" <args>; echo "exit=$?"`.
  Check the exit codes and stderr against the spec.
- http: `PORT=18080 bash "$CLEAN/scripts/run.sh" & pid=$!`, poll
  `curl -fsS 127.0.0.1:18080/health` until it answers, exercise one endpoint,
  then `kill -TERM $pid; wait $pid`.

Fix what fails **in the real workspace**, re-run the check script, then
`rm -rf "$(dirname "$CLEAN")"`. Record the result under *Verification* in
`DELIVERY.md`.
