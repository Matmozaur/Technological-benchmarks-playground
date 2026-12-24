#!/usr/bin/env bash
# usage: bash run_perf.sh <subject_dir> <out_dir>  ->  <out_dir>/perf.json (ALWAYS written)
# PERF_TIMEOUT_S keeps us inside the orchestrator's limit; perf.json is rewritten after every
# metric, so a timeout still leaves the metrics measured so far (missing ones: value null + error).
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUBJECT="${1:?usage: run_perf.sh <subject_dir> <out_dir>}"
OUT="${2:?usage: run_perf.sh <subject_dir> <out_dir>}"
mkdir -p "$OUT"
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
timeout --kill-after=20 "${PERF_TIMEOUT_S:-1020}" python3 "$HERE/perf/perf_main.py" "$SUBJECT" "$OUT"
rc=$?
if [ ! -s "$OUT/perf.json" ]; then
  python3 - "$OUT/perf.json" "$rc" <<'PY'
import json, sys
json.dump({"schema_version": "1.0", "metrics": [],
           "notes": f"perf runner exited {sys.argv[2]} without writing perf.json"},
          open(sys.argv[1], "w"), indent=2)
PY
fi
exit 0
