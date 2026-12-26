#!/usr/bin/env bash
# Shared acceptance harness for specs/booking-service (black-box, technology-agnostic).
# usage: bash run_acceptance.sh <subject_dir> <out_dir>   ->  <out_dir>/acceptance.json (+ acceptance.log)
# Paths may be relative to the caller's cwd. Always writes acceptance.json.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "$#" -ne 2 ]; then
  echo "usage: bash run_acceptance.sh <subject_dir> <out_dir>" >&2
  exit 2
fi
SUBJECT="$1"
OUT="$2"
mkdir -p "$OUT" || exit 3

# harness_lib is copied into $HERE/harness_lib by the workflow helper. Fallbacks for
# running straight from the repository: $HARNESS_LIB_PARENT, then agentic_dev/ (which holds harness_lib/).
LIB_PARENT="$HERE"
if [ ! -d "$HERE/harness_lib" ]; then
  for cand in "${HARNESS_LIB_PARENT:-}" "$HERE/../../.."; do
    if [ -n "$cand" ] && [ -d "$cand/harness_lib" ]; then LIB_PARENT="$(cd "$cand" && pwd)"; break; fi
  done
fi
PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
[ "$LIB_PARENT" != "$HERE" ] && PYTHONPATH="$LIB_PARENT:$PYTHONPATH"
export PYTHONPATH

python3 -B -m harness_lib.runner --subject "$SUBJECT" --tests "$HERE/tests" --out "$OUT"
rc=$?
if [ ! -s "$OUT/acceptance.json" ]; then
  printf '{"schema_version": "1.0", "total": 1, "passed": 0, "failed": 0, "errored": 1, "skipped": 0, "duration_s": 0, "tests": [{"id": "harness:crashed", "requirements": [], "tags": [], "status": "errored", "duration_s": 0, "message": "harness runner exited with code %s without writing acceptance.json"}]}\n' "$rc" > "$OUT/acceptance.json"
  [ "$rc" -eq 0 ] && rc=3
fi
exit "$rc"
