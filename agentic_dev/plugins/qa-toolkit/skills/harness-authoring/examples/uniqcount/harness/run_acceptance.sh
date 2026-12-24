#!/usr/bin/env bash
# usage: bash run_acceptance.sh <subject_dir> <out_dir>  ->  <out_dir>/acceptance.json (ALWAYS written)
# Paths may be relative to the caller's cwd. No `set -e`: the fallback below must always run.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUBJECT="${1:?usage: run_acceptance.sh <subject_dir> <out_dir>}"
OUT="${2:?usage: run_acceptance.sh <subject_dir> <out_dir>}"
mkdir -p "$OUT"
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"   # makes `import harness_lib` work
export PYTHONDONTWRITEBYTECODE=1
python3 -m harness_lib.runner --subject "$SUBJECT" --tests "$HERE/tests" --out "$OUT"
rc=$?
if [ ! -s "$OUT/acceptance.json" ]; then
  python3 - "$OUT/acceptance.json" "$rc" <<'PY'
import json, sys
json.dump({"schema_version": "1.0", "total": 0, "passed": 0, "failed": 0, "errored": 0, "skipped": 0,
           "duration_s": 0.0, "tests": [],
           "error": f"acceptance runner exited {sys.argv[2]} without writing acceptance.json"},
          open(sys.argv[1], "w"), indent=2)
PY
fi
exit "$rc"
