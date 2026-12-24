#!/usr/bin/env bash
# Shared performance harness for specs/smoke-wordfreq (NFR-1).
# usage: bash run_perf.sh <subject_dir> <out_dir>   ->  <out_dir>/perf.json (+ perf_details.json)
# HARNESS_PERF_SCALE (default 1.0) scales every workload (0.01 = quick self-check).
# Paths may be relative to the caller's cwd. Always writes perf.json.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "$#" -ne 2 ]; then
  echo "usage: bash run_perf.sh <subject_dir> <out_dir>" >&2
  exit 2
fi
SUBJECT="$1"
OUT="$2"
mkdir -p "$OUT" || exit 3

LIB_PARENT="$HERE"
if [ ! -d "$HERE/harness_lib" ]; then
  for cand in "${HARNESS_LIB_PARENT:-}" "$HERE/../../../plugins/qa-toolkit"; do
    if [ -n "$cand" ] && [ -d "$cand/harness_lib" ]; then LIB_PARENT="$(cd "$cand" && pwd)"; break; fi
  done
fi
PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
[ "$LIB_PARENT" != "$HERE" ] && PYTHONPATH="$LIB_PARENT:$PYTHONPATH"
export PYTHONPATH

python3 -B "$HERE/perf/perf_wordfreq.py" "$SUBJECT" "$OUT"
rc=$?
if [ ! -s "$OUT/perf.json" ]; then
  printf '{"schema_version": "1.0", "metrics": [], "notes": "perf harness exited with code %s without writing perf.json"}\n' "$rc" > "$OUT/perf.json"
  [ "$rc" -eq 0 ] && rc=3
fi
exit "$rc"
