#!/usr/bin/env python3
"""Stop gate for the bench-builder subagent: no finishing while the delivery contract is unmet.

Registered as a `Stop` hook in .claude/agents/bench-builder.md (Claude Code runs it
when that subagent tries to finish). It finds the builder's workspace from the
guard's claim (agentic_dev/work/.guard/<agent_id>.json, written by bench_guard.py)
or, failing that, from the `WORKSPACE: <path>` line of the builder's brief in its
transcript, and validates it with agentic_dev/agentic_bench/delivery_rules.py.

On problems it prints {"decision": "block", "reason": "..."} so the builder keeps
going and fixes them, at most MAX_BLOCKS times per workspace (counter in
<workspace>/.claude/.delivery_hook_blocks). Set AGENTIC_BENCH_ENFORCE_DELIVERY=0
to disable it. On any error it allows the stop. Standard library only.
"""
import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("CLAUDE_PROJECT_DIR") or HERE.parents[1])
RULES_DIR = REPO / "agentic_dev" / "agentic_bench"
COUNTER_FILE = Path(".claude") / ".delivery_hook_blocks"
DEFAULT_MAX_BLOCKS = 3
SKILL_SCRIPT = REPO / ".claude" / "skills" / "bench-builder-delivery-contract" / "scripts" / "check_delivery.py"
WORKSPACE_LINE = re.compile(r"WORKSPACE:\s*(\S+)")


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


def find_workspace(event: dict):
    """The builder's workspace: from the guard claim, else from its brief."""
    agent_id = event.get("agent_id")
    if agent_id:
        claim_file = REPO / "agentic_dev" / "work" / ".guard" / (re.sub(r"[^A-Za-z0-9._-]", "_", agent_id)[:120] + ".json")
        try:
            claim = json.loads(claim_file.read_text(encoding="utf-8"))
            if claim.get("role") == "builder" and claim.get("run") and claim.get("tech"):
                return REPO / "agentic_dev" / "work" / claim["run"] / "builds" / claim["tech"] / "workspace"
        except (OSError, ValueError):
            pass
    transcript = event.get("agent_transcript_path") or event.get("transcript_path")
    if transcript:
        try:
            with open(transcript, encoding="utf-8", errors="replace") as f:
                head = f.read(200_000)
            m = WORKSPACE_LINE.search(head.replace("\\n", "\n"))
            if m:
                return Path(m.group(1).rstrip('",.`\\'))
        except OSError:
            pass
    return None


def decide(event: dict, env=None):
    """Return the JSON-able decision dict, or None to allow the stop."""
    env = os.environ if env is None else env
    if env.get("AGENTIC_BENCH_ENFORCE_DELIVERY") == "0":
        return None
    workspace = find_workspace(event)
    if workspace is None or not workspace.is_dir():
        return None
    key = "builder"
    counter_path = workspace / COUNTER_FILE
    counts = _load_counts(counter_path)
    used = int(counts.get(key, 0) or 0)
    limit = _max_blocks()

    if used >= limit:
        # Covers both "already continuing because of this hook" (stop_hook_active)
        # and a fresh stop after the budget of blocks was spent.
        return None

    sys.path.insert(0, str(RULES_DIR))
    import delivery_rules  # noqa: E402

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
        "The delivery contract is not met yet (stop blocked %d/%d; see the "
        "bench-builder-delivery-contract skill). Fix these before finishing:" % (used, limit),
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
