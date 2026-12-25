#!/usr/bin/env python3
"""PreToolUse guard for the agentic_dev benchmark subagents (information barriers).

Registered in the frontmatter of the bench-* agents in .claude/agents/, so it only
runs for tool calls made by those subagents:

    python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/bench_guard.py" <role>

Roles and what they may touch inside the repository (paths outside the repo, such
as /tmp, toolchain caches and system directories, are not restricted here):

    builder       its own  agentic_dev/work/<run>/builds/<tech>/  (read + write)
    qa-plan       agentic_dev/work/<run>/qa/plan/                  (read + write)
    qa-tech       agentic_dev/work/<run>/qa/<tech>/                (read + write)
    qa-calibrate  agentic_dev/work/<run>/qa/calibration/           (read + write)

agentic_dev/runs/ (the measured outputs) is off limits to every benchmark agent.

Every role may also read .claude/skills/ (the toolkit skills and their scripts) and
agentic_dev/harness_lib/. Nobody may write anywhere else in the repo.

The first run path a subagent touches *claims* its run and technology (stored per
agent_id in agentic_dev/work/.guard/). After that, other technologies and other
runs are off limits, so parallel builders can't peek at each other. Bash commands
are checked by scanning them for repository paths and for forbidden names
(qa_notes, scorecards, the rubric, other builds). This is a best-effort barrier
against accidents and curiosity, not a security boundary.

Exit 2 with a reason on stderr blocks the tool call; the agent sees the reason.
Any internal error allows the call (exit 0), so the hook never breaks a session.
Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

ROLES = ("builder", "qa-plan", "qa-tech", "qa-calibrate")
FILE_KEYS = ("file_path", "path", "notebook_path")
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
RUN_PATH = re.compile(r"agentic_dev/work/([A-Za-z0-9._-]+)(?:/([a-z]+)(?:/([A-Za-z0-9._+-]+))?)?")
OUTPUTS = "agentic_dev/runs"
# Names a builder must never reference, in any tool call.
BUILDER_FORBIDDEN = ("qa_notes", "scorecard", "agentic_dev/specs", "agentic_dev/rubric",
                     "RUBRIC.md", "TEST_PLAN", "CHANGE_REQUEST", "harness_results")


class Deny(Exception):
    pass


def repo_root(event: dict) -> Path:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    return here.parents[2] if len(here.parents) > 2 else Path(event.get("cwd") or ".").resolve()


def claims_dir(repo: Path) -> Path:
    return repo / "agentic_dev" / "work" / ".guard"


def load_claim(repo: Path, agent_id: str | None) -> dict:
    if not agent_id:
        return {}
    try:
        return json.loads((claims_dir(repo) / f"{safe(agent_id)}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_claim(repo: Path, agent_id: str | None, claim: dict) -> None:
    if not agent_id:
        return
    d = claims_dir(repo)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".{safe(agent_id)}.tmp"
    tmp.write_text(json.dumps(claim), encoding="utf-8")
    os.replace(tmp, d / f"{safe(agent_id)}.json")


def safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", text)[:120]


def rel_to_repo(path: str, cwd: str, repo: Path) -> str | None:
    """Repo-relative posix path, or None when the path lies outside the repo."""
    p = Path(os.path.expanduser(path))
    if not p.is_absolute():
        p = Path(cwd or repo) / p
    try:
        return Path(os.path.normpath(str(p))).relative_to(repo).as_posix()
    except ValueError:
        try:
            return p.resolve().relative_to(repo).as_posix()
        except (ValueError, OSError):
            return None


def run_refs(text: str) -> list[tuple[str, str | None, str | None]]:
    return [(m.group(1), m.group(2), m.group(3)) for m in RUN_PATH.finditer(text)
            if m.group(1) != ".guard"]


def scope_of(role: str, ref: tuple[str, str | None, str | None]) -> tuple[str, str | None] | None:
    """(run, tech) a run path would claim for this role, if any."""
    run, area, name = ref
    if role == "builder" and area == "builds" and name:
        return run, name
    if role == "qa-tech" and area in ("qa", "builds") and name and name not in ("plan", "calibration"):
        return run, name
    if role == "qa-plan" and area == "qa":
        return run, None
    if role == "qa-calibrate" and area == "qa" and name == "calibration":
        return run, None
    return None


def check_ref(role: str, claim: dict, ref: tuple[str, str | None, str | None], write: bool) -> None:
    run, area, name = ref
    if claim.get("run") and run != claim["run"]:
        raise Deny(f"run {run} is not the run you were assigned ({claim['run']})")
    tech = claim.get("tech")
    if role == "builder":
        if area is None:
            return
        if area != "builds":
            raise Deny(f"builders may not access runs/{run}/{area} (QA and spec material are hidden)")
        if name and tech and name != tech:
            raise Deny(f"builders may not access another technology's build ({name})")
        return
    if role == "qa-plan":
        if area == "builds":
            raise Deny("the harness author must never see an implementation (builds/ is off limits)")
        if area == "qa" and name and name != "plan":
            raise Deny(f"the harness author works in qa/plan only, not qa/{name}")
        return
    if role == "qa-tech":
        if area in ("qa", "builds") and name and tech and name != tech and name != "plan":
            raise Deny(f"you evaluate {tech}; other technologies ({name}) are off limits")
        if area == "qa" and name in ("plan", "calibration") and write:
            raise Deny(f"qa/{name} is read-only for evaluators")
        return
    if role == "qa-calibrate":
        if area is not None and not (area == "qa" and name in (None, "calibration")):
            raise Deny("the calibrator works only in qa/calibration/ (it holds copies of everything it needs)")


def check_file(role: str, claim: dict, rel: str, write: bool) -> None:
    """A repo-relative path from a file tool."""
    if rel.startswith((".claude/skills/", "agentic_dev/harness_lib/")) or rel in (".claude/skills",
                                                                                 "agentic_dev/harness_lib"):
        if write:
            raise Deny(f"{rel} is part of the benchmark toolkit and read-only")
        return
    refs = run_refs(rel)
    if not refs or not rel.startswith("agentic_dev/work/"):
        raise Deny(f"{rel} is outside your assigned run directory; stay in the paths your brief names")
    ref = refs[0]
    if ref[1] is None or ref[2] is None:
        raise Deny(f"{rel}: listing or editing run directories outside your own area is not allowed")
    check_ref(role, claim, ref, write)


def check_text(role: str, claim: dict, text: str) -> None:
    """A Bash command or a search pattern: scan it for repo paths and names."""
    if OUTPUTS in text:
        raise Deny("agentic_dev/runs/ holds the measured outputs and is off limits to benchmark agents")
    if role == "builder":
        for word in BUILDER_FORBIDDEN:
            if word in text:
                raise Deny(f"builders may not reference {word!r}")
    for ref in run_refs(text):
        check_ref(role, claim, ref, write=False)


def decide(role: str, event: dict) -> str | None:
    """Reason to deny, or None to allow. Updates the claim as a side effect."""
    if role not in ROLES:
        return None
    repo = repo_root(event)
    tool = event.get("tool_name") or ""
    ti = event.get("tool_input") or {}
    cwd = event.get("cwd") or str(repo)
    agent_id = event.get("agent_id")
    claim = load_claim(repo, agent_id)
    write = tool in WRITE_TOOLS

    paths = [ti[k] for k in FILE_KEYS if isinstance(ti.get(k), str) and ti[k]]
    texts = []
    if tool == "Bash" and isinstance(ti.get("command"), str):
        texts.append(ti["command"])
    if tool in ("Glob", "Grep") and isinstance(ti.get("pattern"), str):
        texts.append(ti["pattern"])
    if not paths and tool in ("Glob", "Grep"):
        paths.append(cwd)

    rels = []
    for p in paths:
        rel = rel_to_repo(p, cwd, repo)
        if rel is not None:
            rels.append(rel)
    # Claim on first contact with a run path.
    if not claim.get("run"):
        for candidate in rels + texts:
            for ref in run_refs(candidate):
                sc = scope_of(role, ref)
                if sc:
                    claim = {"role": role, "run": sc[0], "tech": sc[1]}
                    break
            if claim.get("run"):
                save_claim(repo, agent_id, claim)
                break
    try:
        for rel in rels:
            check_file(role, claim, rel, write)
        for text in texts:
            check_text(role, claim, text)
        if role == "builder":
            for rel in rels:
                check_text(role, claim, rel)
    except Deny as exc:
        return f"bench_guard ({role}): {exc}"
    return None


def main() -> int:
    role = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        raw = sys.stdin.read()
        event = json.loads(raw) if raw.strip() else {}
        reason = decide(role, event if isinstance(event, dict) else {})
    except Exception:  # noqa: BLE001 - never break the session because of the guard
        return 0
    if reason:
        sys.stderr.write(reason + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
