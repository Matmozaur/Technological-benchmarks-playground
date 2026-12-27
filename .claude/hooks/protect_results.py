#!/usr/bin/env python3
"""PreToolUse guard: benchmark outputs are produced by runners, never hand-edited.

Wired in .claude/settings.json for the matcher "Edit|Write|NotebookEdit".
Reads the hook event JSON on stdin and denies (exit code 2, reason on stderr,
which Claude Code shows to Claude) any edit whose target lies inside

  * a suite's ``results/`` directory (``<suite>/results/**`` e.g.
    core_language/results/**, the repo-root ``results/`` and legacy ``old/**/results/``),
    the output of every suite runner, or
  * ``agentic_dev/runs/**`` (agentic benchmark runs: builds, QA scorecards, scores) or
    ``website/published/**`` (the copies of runs shown on the website).

Everything else is allowed (exit 0). Paths are resolved relative to the event's
``cwd`` and symlinks are followed. Paths outside the repo are always allowed.
The hook never blocks because of its own failure: any exception -> allow.

Escape hatch for humans: start Claude Code with BENCH_ALLOW_RESULTS_EDIT=1.
Standard library only.
"""
import json
import os
import sys

PROTECTED_DIR_NAMES = {"results"}          # any directory component with this name
PROTECTED_PREFIXES = [("agentic_dev", "runs"), ("website", "published")]  # repo-relative path prefixes


def repo_root(event):
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return env
    # .claude/hooks/protect_results.py -> repo root is two levels above .claude/hooks
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def target_path(event):
    tool_input = event.get("tool_input") or {}
    for key in ("file_path", "notebook_path", "path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def violation(event):
    """Return a denial reason, or None when the edit is allowed."""
    raw = target_path(event)
    if raw is None:
        return None
    cwd = event.get("cwd") or os.getcwd()
    path = raw if os.path.isabs(raw) else os.path.join(cwd, raw)
    path = os.path.realpath(path)
    root = os.path.realpath(repo_root(event))
    rel = os.path.relpath(path, root)
    if rel == os.curdir or rel.split(os.sep)[0] == os.pardir:
        return None  # outside the repo
    parts = rel.split(os.sep)
    lowered = [p.lower() for p in parts]  # /mnt/c and macOS volumes are case-insensitive
    for prefix in PROTECTED_PREFIXES:
        if tuple(lowered[: len(prefix)]) == prefix:
            return (f"{rel} is inside {'/'.join(prefix)}/, which holds agentic benchmark run "
                    "outputs (builds, QA scorecards, scores). They are produced only by "
                    "`python3 -m agentic_bench ...`; re-run the relevant phase "
                    "(e.g. `qa <run_id> --phase evaluate --force`, `score <run_id>`) "
                    "instead of editing them.")
    for i, part in enumerate(lowered[:-1]):  # directory components only
        # Only a suite's own output dir counts: <repo>/results, <suite>/results, or the
        # legacy old/**/results. Unrelated dirs that happen to be called "results"
        # (e.g. a skill named results) stay editable.
        if part in PROTECTED_DIR_NAMES and (i <= 1 or lowered[0] == "old"):
            where = "/".join(parts[: i + 1])
            return (f"{rel} is inside {where}/, a benchmark results directory. Results are "
                    "written only by the suite's runner (e.g. `make bench` / `make local-run` "
                    "in core_language); re-run the benchmark instead of editing its output.")
    return None


def main():
    try:
        if os.environ.get("BENCH_ALLOW_RESULTS_EDIT") == "1":
            return 0
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            return 0
        reason = violation(event)
    except Exception:  # never block because the guard itself broke
        return 0
    if reason:
        sys.stderr.write("Blocked by .claude/hooks/protect_results.py: " + reason + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
