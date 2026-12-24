#!/usr/bin/env python3
"""Stop hook: keep a builder from finishing while the delivery contract is unmet.

Active only when AGENTIC_BENCH_ENFORCE_DELIVERY=1 and AGENTIC_BENCH_PHASE=build
(set by the agentic_bench orchestrator). Otherwise, and on any error, it allows
the stop (exit 0, no output).

When active it validates the workspace (the hook input's `cwd`) with
delivery_rules.check_workspace(). If there are problems it prints
{"decision": "block", "reason": "..."} so Claude continues and fixes them —
at most MAX_BLOCKS times per session (counter kept in
<workspace>/.claude/.delivery_hook_blocks), after which stopping is allowed.

Standard library only. See docs/ARCHITECTURE.md §5.1.
"""
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # plugin dir may be read-only; keep it clean

HERE = Path(__file__).resolve().parent
COUNTER_FILE = Path(".claude") / ".delivery_hook_blocks"
DEFAULT_MAX_BLOCKS = 3
SKILL_SCRIPT = HERE.parent / "skills" / "delivery-contract" / "scripts" / "check_delivery.py"


def _max_blocks() -> int:
    try:
        return max(0, int(os.environ.get("AGENTIC_BENCH_DELIVERY_MAX_BLOCKS", DEFAULT_MAX_BLOCKS)))
    except ValueError:
        return DEFAULT_MAX_BLOCKS


def _read_event() -> dict:
    try:
        raw = sys.stdin.read()
        event = json.loads(raw) if raw.strip() else {}
        return event if isinstance(event, dict) else {}
    except Exception:
        return {}


def _load_counts(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_counts(path: Path, counts: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(counts, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(str(tmp), str(path))
        return True
    except Exception:
        return False


def decide(event: dict, env=None):
    """Return the JSON-able decision dict, or None to allow the stop."""
    env = os.environ if env is None else env
    if env.get("AGENTIC_BENCH_ENFORCE_DELIVERY") != "1" or env.get("AGENTIC_BENCH_PHASE") != "build":
        return None

    workspace = Path(event.get("cwd") or env.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    if not workspace.is_dir():
        return None
    key = "%s:%s" % (event.get("session_id") or "unknown", env.get("AGENTIC_BENCH_PHASE"))
    counter_path = workspace / COUNTER_FILE
    counts = _load_counts(counter_path)
    used = int(counts.get(key, 0) or 0)
    limit = _max_blocks()

    if used >= limit:
        # Covers both "already continuing because of this hook" (stop_hook_active)
        # and a fresh stop after the budget of blocks was spent.
        return None

    sys.path.insert(0, str(HERE))
    import delivery_rules  # noqa: E402  (local module next to this file)

    result = delivery_rules.check_workspace(workspace)
    if result.ok:
        return None

    used += 1
    counts[key] = used
    if not _save_counts(counter_path, counts) and event.get("stop_hook_active"):
        # Cannot persist the counter (read-only workspace?): block at most once per
        # stop chain so the session can never loop forever.
        return None

    lines = [
        "The delivery contract is not met yet (stop blocked %d/%d; see the builder-toolkit "
        "delivery-contract skill). Fix these before finishing:" % (used, limit),
    ]
    lines.extend("- " + p for p in result.problems)
    if result.warnings:
        lines.append("Also worth fixing (not blocking):")
        lines.extend("- " + w for w in result.warnings[:10])
    lines.append(
        "Re-check with: python3 \"%s\" . — If something genuinely cannot be finished, still produce "
        "every required file, mark the requirement partial/not_done in DELIVERY.md and delivery.json, "
        "and list it under known_limitations." % SKILL_SCRIPT
    )
    if used >= limit:
        lines.append("This is the last block; the next stop will be allowed regardless.")
    return {"decision": "block", "reason": "\n".join(lines)}


def main() -> int:
    try:
        decision = decide(_read_event())
        if decision:
            sys.stdout.write(json.dumps(decision) + "\n")
    except BaseException:  # never break the agent's session because of the hook
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
