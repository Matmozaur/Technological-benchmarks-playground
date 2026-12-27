#!/usr/bin/env python3
"""PreToolUse guard for the agentic_dev benchmark subagents (information barriers).

Registered in the frontmatter of the bench-* agents in .claude/agents/, so it only
runs for tool calls made by those subagents:

    python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/bench_guard.py" <role>

Roles and what they may touch inside the repository (paths outside the repo, such
as /tmp, toolchain caches and system directories, are not restricted here):

    builder   its own agentic_dev/work/<run>/builds/<tech>/   (read + write)
    qa        its own agentic_dev/work/<run>/qa/<tech>/       (read + write)

agentic_dev/runs/ (the measured outputs) and the website's copies of them
(website/published/, website/_site/, the gh-pages branch) are off limits to every
benchmark agent.

Every role may also read its own toolkit skills (.claude/skills/bench-<role>-*) and
agentic_dev/harness_lib/. Nobody may write anywhere else in the repo.

MCP tools are off for every benchmark agent: they differ per machine, and bench-results
shows the rubric and past scorecards. Claude Code's transcripts and the public copy of
this repository (which holds specs and harnesses) are off limits too.

The first run path a subagent touches *claims* its run and technology (stored per
agent_id in agentic_dev/work/.guard/). After that, other technologies and other
runs are off limits, so parallel builders can't peek at each other. Bash commands
are checked by scanning them for repository paths and for forbidden names
(the specs and their harnesses, the rubric, QA results), and by resolving relative
paths against the directory the command has changed to. This is a best-effort barrier
against accidents and curiosity, not a security boundary.

Exit 2 with a reason on stderr blocks the tool call; the agent sees the reason.
Any internal error allows the call (exit 0), so the hook never breaks a session.
Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.dont_write_bytecode = True

ROLES = ("builder", "qa")
FILE_KEYS = ("file_path", "path", "notebook_path")
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
RUN_PATH = re.compile(r"agentic_dev/work/([A-Za-z0-9._-]+)(?:/([a-z]+)(?:/([A-Za-z0-9._+-]+))?)?")
OUTPUTS = ("agentic_dev/runs", "website/published", "website/_site", "gh-pages",
           "github.io/Technological-benchmarks-playground")
PUBLIC_COPY = "matmozaur/technological-benchmarks-playground"     # on GitHub, compared in lower case
# Transcripts of other agents; an agent's own long tool outputs are stored in tool-results/.
TRANSCRIPTS = re.compile(r"\.claude/projects(?![^\s\"']*/tool-results/)")
MCP_TOOLS = ("mcp__", "ListMcpResource", "ReadMcpResource")
TEXT_KEYS = {"Bash": ("command",), "Glob": ("pattern",), "Grep": ("pattern", "glob"), "WebFetch": ("url", "prompt"),
             "WebSearch": ("query",), "Skill": ("skill", "args"), "Agent": ("prompt",), "Task": ("prompt",)}
TOOLKIT = {"builder": "bench-builder-", "qa": "bench-qa-"}
# Names a builder must never reference, in any tool call.
BUILDER_FORBIDDEN = ("agentic_dev/specs", "agentic_dev/rubric", "RUBRIC.md", "scorecard", "harness_results",
                     "run_acceptance", "run_perf")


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
    if role == "qa" and area == "qa" and name:
        return run, name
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
    if role == "qa":
        if area == "builds":
            raise Deny("evaluators work on the clean copy in qa/<tech>/subject, not on the builder's workspace")
        if area == "qa" and name and tech and name != tech:
            raise Deny(f"you evaluate {tech}; other technologies ({name}) are off limits")


def check_file(role: str, claim: dict, rel: str, write: bool) -> None:
    """A repo-relative path from a file tool."""
    if rel.startswith((f".claude/skills/{TOOLKIT[role]}", "agentic_dev/harness_lib/")) or rel == "agentic_dev/harness_lib":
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
    """A Bash command, search pattern, URL or prompt: scan it for repo paths and names."""
    if PUBLIC_COPY in text.lower():
        raise Deny("the public copy of this repository is off limits to benchmark agents")
    if TRANSCRIPTS.search(text):
        raise Deny("Claude Code's transcripts are off limits to benchmark agents")
    for name in OUTPUTS:
        if name in text:
            raise Deny(f"{name} holds measured outputs and is off limits to benchmark agents")
    if role == "builder":
        for word in BUILDER_FORBIDDEN:
            if word in text:
                raise Deny(f"builders may not reference {word!r}")
    for ref in run_refs(text):
        check_ref(role, claim, ref, write=False)


HEREDOC = re.compile(r"(?<!<)<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n.*?^[ \t]*\2[ \t]*$", re.S | re.M)
VARIABLE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
ASSIGNMENT = re.compile(r"(\w+)=(.*)", re.S)
PREFIX_WORDS = {"if", "then", "else", "elif", "while", "until", "do", "time", "exec", "command", "sudo", "env", "!", "{"}
OPERATORS = ";&|()<>\n"


def check_command(role: str, claim: dict, command: str, cwd: str, repo: Path) -> None:
    """Follow the `cd`s of a Bash command and check every path it names, relative ones included.
    Whatever can't be resolved (command substitution, unknown variables) is let through."""
    command = HEREDOC.sub(r"\3\n", command.replace("\\\n", " "))     # file contents are not paths
    command = re.sub(r"^[ \t]*#.*$", "", command, flags=re.M)
    lex = shlex.shlex(command, posix=True, punctuation_chars=OPERATORS)
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    words: list[str] = []
    try:
        for word in lex:
            words.append(word)
    except ValueError:      # unbalanced quotes: check what was read so far
        pass
    here: Path | None = Path(cwd)
    names = dict(os.environ)
    stack: list[Path | None] = []
    repos: set[Path] = set()          # directories this command runs `git init` in
    at_start, redirect, program = True, False, ""

    def expand(word: str) -> str | None:
        names.update(PWD=str(here) if here else "$", OLDPWD="$")
        text = VARIABLE.sub(lambda m: names.get(m.group(1) or m.group(2), m.group(0)), word)
        return None if "$" in text or "`" in text else os.path.expanduser(text)

    def resolve(word: str | None) -> Path | None:
        if not word or (here is None and not word.startswith("/")):
            return None
        return Path(os.path.normpath(os.path.join(str(here or "/"), word)))

    def check_path(word: str, always: bool = False) -> None:
        if "://" in word:
            return
        glob = re.search(r"[*?\[{]", word)
        if glob:
            word = word[: glob.start()].rpartition("/")[0]
        target = resolve(word)
        rel = rel_to_repo(str(target), "/", repo) if target else None
        if rel is not None and (always or word.startswith("/") or ".." in word.split("/") or os.path.lexists(target)):
            check_file(role, claim, rel, write=False)

    k = 0
    while k < len(words):
        word, k = words[k], k + 1
        if word and all(c in OPERATORS for c in word):
            for c in word:
                if c == "(":
                    stack.append(here)
                elif c == ")" and stack:
                    here = stack.pop()
            redirect = ">" in word and "&" not in word
            if set(word) & set(";|()\n") or word in ("&", "&&"):
                at_start, program = True, ""
            continue
        assigned = ASSIGNMENT.fullmatch(word) if at_start else None
        if assigned:
            value = expand(assigned.group(2))
            names[assigned.group(1)] = value if value is not None else "$"
            continue
        if at_start and word in PREFIX_WORDS:
            continue
        text = expand(word)
        if at_start:
            at_start, program = False, word
            if word == "git":
                args = []
                for w in words[k:]:
                    if w and all(c in OPERATORS for c in w):
                        break
                    args.append(w)
                where = resolve(expand(args[1])) if len(args) > 1 and args[0] == "-C" else here
                if "init" in args and where:
                    repos.add(where)
                elif where and not {"clone", "--no-index", "--version", "config"} & set(args):
                    check_git(where, repos, repo)
            if text and "/" in text:
                check_path(text)
            continue
        if program in ("cd", "pushd"):
            if word.startswith("-") and word != "-":
                continue
            if text is not None and word != "-":
                check_path(text)
            here = resolve(text) if text is not None and word != "-" else None
            program = "cd done"
            continue
        if text is None or (program == "jq" and text.startswith(".")):      # a jq filter, not a path
            continue
        check_path(text, always=redirect)
        redirect = False
        if "=" in text:
            check_path(text.partition("=")[2])
        for m in re.finditer(r"(?:\.\./)+[\w./-]*", text):       # -I../x, or a path inside a script argument
            if m.group(0) != text:
                check_path(m.group(0))


def check_git(where: Path, repos: set[Path], repo: Path) -> None:
    """git in a directory without its own repository would show the benchmark's history."""
    if rel_to_repo(str(where), "/", repo) is None:
        return
    for d in (where, *where.parents):
        if d == repo:
            raise Deny("git here would read the benchmark repository; use it only inside your own repository")
        if d in repos or (d / ".git").exists():
            return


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
    texts = [ti[k] for k in TEXT_KEYS.get(tool, ()) if isinstance(ti.get(k), str)]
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
        if tool.startswith(MCP_TOOLS):
            raise Deny("MCP tools are not available to benchmark agents")
        if tool == "Skill" and str(ti.get("skill") or "").startswith(("bench-", "core-bench-")) \
                and not str(ti["skill"]).startswith(TOOLKIT[role]):
            raise Deny(f"the skill {ti['skill']} is not part of your toolkit")
        for p in paths:
            if TRANSCRIPTS.search(p):
                raise Deny("Claude Code's transcripts are off limits to benchmark agents")
        for rel in rels:
            check_file(role, claim, rel, write)
        for text in texts:
            check_text(role, claim, text)
        if tool == "Bash" and texts:
            check_command(role, claim, texts[0], cwd, repo)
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
