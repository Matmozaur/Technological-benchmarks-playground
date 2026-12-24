#!/usr/bin/env python3
"""Stand-in for the `claude` CLI, used by the test suite (docs/ARCHITECTURE.md §11).

Use its absolute path as `claude.bin` (`--set claude.bin="/abs/tests/fake_claude.py"`).
It accepts the flags `claude_runner.build_argv()` produces (unknown flags are
ignored), emits realistic `--output-format stream-json` and does scripted work
in its cwd based on AGENTIC_BENCH_ROLE / AGENTIC_BENCH_PHASE:

  builder/prepare   PLAN.md, EXTENSIONS.md, a project skill, a subagent, .mcp.json,
                    an enabled plugin entry in .claude/settings.json
  builder/build     a complete wordfreq delivery for specs/smoke-wordfreq
  qa/plan           TEST_PLAN.md, CHANGE_REQUEST.md and a stdlib-only harness/
  qa/evaluate       scorecard.json (§8), QA_REPORT.md, evidence/, a change in probe/
  qa/calibrate      calibration.json (§7.4)
  qa + --resume + prompt mentioning "scorecard"  -> a valid scorecard.json (repair)

Scenario per technology (AGENTIC_BENCH_TECH):
  FAKE_CLAUDE_SCENARIOS="python=good,go=buggy,rust=nodelivery"   (default: good)
Keys may also be "<tech>/<phase>" (e.g. "go/evaluate=timeout"), "*/<phase>" or "*".
  good        correct implementation, everything delivered
  buggy       delivers, but ties are not sorted by word and usage errors exit 1 (not 2)
  nodelivery  writes some code, no delivery.json
  timeout     emits a little output, then sleeps FAKE_CLAUDE_SLEEP_S (default 600 s)
  budget      partial work, then result subtype error_max_budget_usd (is_error true)
  badcard     builder: like good; qa/evaluate: an invalid scorecard first, a valid one
              when resumed with the repair prompt
Other env: FAKE_CLAUDE_LOG (append one JSON line per invocation), FAKE_CLAUDE_DELAY_S
(sleep before finishing), HARNESS_PERF_SCALE (size of the fake harness perf workload).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
AGENTIC_DEV = HERE.parent
RUBRIC_TOML = AGENTIC_DEV / "rubric" / "rubric.toml"

VALUE_FLAGS = {
    "--model", "--session-id", "--resume", "-r", "--max-turns", "--max-budget-usd", "--output-format",
    "--permission-mode", "--plugin-dir", "--mcp-config", "--effort", "--setting-sources",
    "--input-format", "--append-system-prompt", "--system-prompt", "--add-dir", "--allowedTools",
    "--allowed-tools", "--disallowedTools", "--disallowed-tools", "--settings", "--agents",
    "--fallback-model", "--agent",
}
BOOL_FLAGS = {
    "-p", "--print", "--verbose", "--strict-mcp-config", "--dangerously-skip-permissions",
    "--include-partial-messages", "--fork-session", "--continue", "-c", "--debug",
}


# ============================================================== CLI parsing
def parse_args(argv: list[str]) -> dict:
    a: dict = {"prompt": None, "plugin_dirs": [], "mcp_configs": [], "flags": [], "unknown": []}
    i = 0
    while i < len(argv):
        tok = argv[i]
        i += 1
        if tok in ("-p", "--print"):
            a["flags"].append("print")
            if a["prompt"] is None and i < len(argv) and not argv[i].startswith("--"):
                a["prompt"] = argv[i]
                i += 1
            continue
        name, eq, inline = tok.partition("=")
        if name in VALUE_FLAGS:
            if eq:
                value = inline
            elif i < len(argv):
                value = argv[i]
                i += 1
            else:
                value = ""
            key = name.lstrip("-").replace("-", "_")
            if name == "-r":
                key = "resume"
            if name == "--plugin-dir":
                a["plugin_dirs"].append(value)
            elif name == "--mcp-config":
                a["mcp_configs"].append(value)
            else:
                a[key] = value
        elif tok in BOOL_FLAGS:
            a["flags"].append(tok.lstrip("-").replace("-", "_"))
        elif tok == "--version" or tok == "-v":
            a["version"] = True
        elif tok.startswith("-"):
            a["unknown"].append(tok)
            if not eq and a["prompt"] is not None and i < len(argv) and not argv[i].startswith("-"):
                a["unknown"].append(argv[i])
                i += 1
        elif a["prompt"] is None:
            a["prompt"] = tok
        else:
            a["unknown"].append(tok)
    if a["prompt"] is None and not sys.stdin.isatty():
        try:
            a["prompt"] = sys.stdin.read()
        except OSError:
            a["prompt"] = ""
    a["prompt"] = a["prompt"] or ""
    return a


def scenario_for(tech: str | None, phase: str) -> str:
    table = {}
    for item in os.environ.get("FAKE_CLAUDE_SCENARIOS", "").split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            table[k.strip()] = v.strip()
    for key in (f"{tech}/{phase}", str(tech), f"*/{phase}", "*"):
        if key in table:
            return table[key]
    return "good"


def _hash(*parts: object) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def log_invocation(args: dict, scenario: str) -> None:
    path = os.environ.get("FAKE_CLAUDE_LOG")
    if not path:
        return
    rec = {
        "ts": time.time(),
        "argv": sys.argv[1:],
        "cwd": os.getcwd(),
        "env": {k: v for k, v in os.environ.items() if k.startswith(("AGENTIC_BENCH", "FAKE_CLAUDE"))},
        "claude_env": sorted(k for k in os.environ if k.startswith("CLAUDE")),
        "scenario": scenario,
        "parsed": {k: v for k, v in args.items()},
    }
    line = (json.dumps(rec) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)


# ============================================================ stream-json
class Session:
    def __init__(self, args: dict, role: str, phase: str, tech: str | None, scenario: str):
        self.args = args
        self.role, self.phase, self.tech, self.scenario = role, phase, tech, scenario
        self.session_id = args.get("resume") or args.get("session_id") or str(uuid.uuid4())
        self.model = args.get("model") or "claude-fake-model"
        self.stream = (args.get("output_format") or "text") == "stream-json"
        self.h = _hash(tech, role, phase, scenario)
        self.n_msgs = 0
        self.n_tools = 0
        self.t0 = time.monotonic()

    def emit(self, obj: dict) -> None:
        if self.stream:
            sys.stdout.write(json.dumps(obj) + "\n")
            sys.stdout.flush()

    def init(self) -> None:
        servers = []
        for cfgfile in self.args.get("mcp_configs", []):
            try:
                data = json.loads(Path(cfgfile).read_text(encoding="utf-8"))
                servers += [{"name": n, "status": "connected"} for n in (data.get("mcpServers") or {})]
            except (OSError, ValueError):
                servers.append({"name": cfgfile, "status": "failed"})
        self.emit({
            "type": "system", "subtype": "init", "cwd": os.getcwd(), "session_id": self.session_id,
            "tools": ["Bash", "Edit", "Glob", "Grep", "Read", "Task", "Write"],
            "mcp_servers": servers, "model": self.model,
            "permissionMode": self.args.get("permission_mode", "default"),
            "slash_commands": [], "apiKeySource": "none", "output_style": "default",
            "plugins": [{"name": Path(p).name, "path": p} for p in self.args.get("plugin_dirs", [])],
            "uuid": str(uuid.uuid4()),
        })

    def _usage(self) -> dict:
        k = self.h % 1000
        return {"input_tokens": 50 + k % 97, "output_tokens": 200 + k % 311,
                "cache_creation_input_tokens": 1000 + k, "cache_read_input_tokens": 5000 + 7 * k}

    def assistant(self, content: list) -> None:
        self.n_msgs += 1
        self.emit({
            "type": "assistant", "parent_tool_use_id": None, "session_id": self.session_id,
            "message": {"id": f"msg_fake_{self.n_msgs:04d}", "type": "message", "role": "assistant",
                        "model": self.model, "content": content, "stop_reason": None,
                        "usage": self._usage()},
        })

    def say(self, text: str) -> None:
        self.assistant([{"type": "text", "text": text}])

    def tool(self, name: str, tool_input: dict, result: str = "ok", is_error: bool = False) -> None:
        self.n_tools += 1
        tid = f"toolu_fake_{self.n_tools:04d}"
        self.assistant([{"type": "tool_use", "id": tid, "name": name, "input": tool_input}])
        self.emit({
            "type": "user", "parent_tool_use_id": None, "session_id": self.session_id,
            "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tid, "content": result, "is_error": is_error}]},
        })

    def write(self, rel: str, content: str, mode: int | None = None) -> None:
        p = Path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        if mode is not None:
            p.chmod(mode)
        self.tool("Write", {"file_path": str(Path.cwd() / rel), "content": content[:200]},
                  f"File created successfully at: {rel}")

    def result(self, subtype: str = "success", is_error: bool = False, text: str = "Done.") -> int:
        delay = float(os.environ.get("FAKE_CLAUDE_DELAY_S", "0") or 0)
        if delay > 0:
            time.sleep(delay)
        mult = {"buggy": 1.6, "nodelivery": 0.7, "budget": 2.5, "badcard": 1.2}.get(self.scenario, 1.0)
        cost = round((0.02 + (self.h % 997) / 997 * 0.4) * mult, 4)
        if self.scenario == "budget":
            try:
                cost = max(cost, float(self.args.get("max_budget_usd") or 0))
            except ValueError:
                pass
        turns = max(self.n_msgs, 1) + self.h % 5 + (6 if self.scenario == "buggy" else 0)
        usage = {k: v * turns for k, v in self._usage().items()}
        duration_ms = int((time.monotonic() - self.t0) * 1000) + 1000 * turns + self.h % 4000
        msg = {
            "type": "result", "subtype": subtype, "is_error": is_error,
            "duration_ms": duration_ms, "duration_api_ms": int(duration_ms * 0.8),
            "num_turns": turns, "result": text, "session_id": self.session_id,
            "total_cost_usd": cost, "usage": usage,
            "modelUsage": {self.model: {"inputTokens": usage["input_tokens"],
                                        "outputTokens": usage["output_tokens"],
                                        "cacheReadInputTokens": usage["cache_read_input_tokens"],
                                        "cacheCreationInputTokens": usage["cache_creation_input_tokens"],
                                        "costUSD": cost}},
            "permission_denials": [], "uuid": str(uuid.uuid4()),
        }
        fmt = self.args.get("output_format") or "text"
        if fmt == "stream-json":
            self.emit(msg)
        elif fmt == "json":
            print(json.dumps(msg))
        else:
            print(text)
        return 1 if is_error else 0


# ============================================================ spec helpers
_REQ_RE = re.compile(r"^\s*[-*]\s+\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)?)\*\*\s*"
                     r"(?:\((?P<priority>MUST|SHOULD|MAY)\))?\s*[:—–-]?\s*(?P<text>.+)$")
SMOKE_IDS = ["FR-1", "FR-2", "FR-3", "FR-4", "FR-5", "FR-6", "IR-1", "NFR-1", "NFR-2"]


def requirement_ids(spec_path: Path = Path("SPEC.md")) -> list[str]:
    try:
        text = spec_path.read_text(encoding="utf-8")
    except OSError:
        return list(SMOKE_IDS)
    try:
        sys.path.insert(0, str(AGENTIC_DEV))
        from agentic_bench.spec import parse_requirements  # type: ignore
        ids = [r.id for r in parse_requirements(text)]
    except Exception:
        ids, in_code = [], False
        for line in text.splitlines():
            if line.strip().startswith("```"):
                in_code = not in_code
                continue
            m = None if in_code else _REQ_RE.match(line)
            if m and m.group("id") not in ids:
                ids.append(m.group("id"))
    return ids or list(SMOKE_IDS)


def qa_categories() -> list[str]:
    try:
        import tomllib
        with open(RUBRIC_TOML, "rb") as f:
            data = tomllib.load(f)
        return [c["id"] for c in data.get("category", []) if c.get("source") in ("qa", "blend")]
    except Exception:
        return ["requirements_completeness", "functional_correctness", "robustness", "performance",
                "resource_efficiency", "code_quality", "architecture", "extensibility", "test_quality",
                "security", "operability"]


# ======================================================= builder: delivery
WORDFREQ_PY = r'''#!/usr/bin/env python3
"""wordfreq - word frequency counter (see README.md and SPEC.md)."""
import collections
import json
import re
import sys

EXIT_OK, EXIT_IO, EXIT_USAGE = 0, 1, @@EXIT_USAGE@@
WORD = re.compile(rb"[a-z0-9]+")
WORD_CHARS = b"abcdefghijklmnopqrstuvwxyz0123456789"
CHUNK = 1 << 20
FORMATS = ("text", "json")


class UsageError(Exception):
    pass


def parse_args(argv):
    """Options and FILE in any order; `--opt N` and `--opt=N`; last occurrence wins."""
    opts = {"top": None, "min_length": 1, "format": "text", "file": "-"}
    files = []
    only_files = False
    i = 0
    while i < len(argv):
        arg = argv[i]
        i += 1
        if only_files or arg == "-" or not arg.startswith("-"):
            files.append(arg)
            continue
        if arg == "--":
            only_files = True
            continue
        name, eq, value = arg.partition("=")
        if name not in ("--top", "--min-length", "--format"):
            raise UsageError("unknown option %s" % name)
        if not eq:
            if i >= len(argv):
                raise UsageError("option %s requires a value" % name)
            value = argv[i]
            i += 1
        if name == "--format":
            if value not in FORMATS:
                raise UsageError("unknown format %r (expected text or json)" % value)
            opts["format"] = value
        else:
            if not re.fullmatch(r"[0-9]+", value) or int(value) < 1:
                raise UsageError("%s expects an integer >= 1, got %r" % (name, value))
            opts["top" if name == "--top" else "min_length"] = int(value)
    if len(files) > 1:
        raise UsageError("at most one FILE may be given (got %d)" % len(files))
    if files:
        opts["file"] = files[0]
    return opts


def count_words(stream):
    """Streaming count: memory grows with the number of unique words, not the input size."""
    counts = collections.Counter()
    parts = []                                   # pieces of a word spanning chunk boundaries
    while True:
        chunk = stream.read(CHUNK)
        if not chunk:
            break
        chunk = chunk.lower()                    # ASCII-only lowercasing on bytes
        if parts:
            rest = chunk.lstrip(WORD_CHARS)
            if not rest:
                parts.append(chunk)
                continue
            parts.append(chunk[:len(chunk) - len(rest)])
            counts[b"".join(parts)] += 1
            parts = []
            chunk = rest
        body = chunk.rstrip(WORD_CHARS)
        if len(body) < len(chunk):
            parts.append(chunk[len(body):])
        counts.update(WORD.findall(body))
    if parts:
        counts[b"".join(parts)] += 1
    return counts


def render(counts, opts):
    items = [(w, c) for w, c in counts.items() if len(w) >= opts["min_length"]]
    items.sort(key=@@SORT_KEY@@)
    total, unique = sum(c for _, c in items), len(items)
    top = items if opts["top"] is None else items[:opts["top"]]
    if opts["format"] == "json":
        doc = {"total_words": total, "unique_words": unique,
               "top": [{"word": w.decode("ascii"), "count": c} for w, c in top]}
        return json.dumps(doc) + "\n"
    return "".join("%d\t%s\n" % (c, w.decode("ascii")) for w, c in top)


def fail(message, code):
    sys.stderr.write("wordfreq: %s\n" % " ".join(str(message).split()))
    return code


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        opts = parse_args(argv)
    except UsageError as e:
        return fail(e, EXIT_USAGE)
    try:
        if opts["file"] == "-":
            stdin = sys.stdin.buffer if sys.stdin is not None else None
            counts = count_words(stdin) if stdin is not None else collections.Counter()
        else:
            with open(opts["file"], "rb") as f:
                counts = count_words(f)
    except OSError as e:
        return fail("cannot read %r: %s" % (opts["file"], e.strerror or e), EXIT_IO)
    out = render(counts, opts).encode("ascii")
    try:
        sys.stdout.buffer.write(out)
        sys.stdout.buffer.flush()
    except BrokenPipeError:
        pass
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
'''

TEST_WORDFREQ_PY = r'''import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROG = os.path.join(ROOT, "wordfreq.py")


def run(args, stdin=b""):
    p = subprocess.run([sys.executable, PROG] + list(args), input=stdin, capture_output=True, timeout=60)
    return p.returncode, p.stdout.decode(), p.stderr.decode()


class WordfreqTest(unittest.TestCase):
    def test_counts_sorted_by_count(self):
        self.assertEqual(run([], b"b a b c b a")[:2], (0, "3\tb\n2\ta\n1\tc\n"))

    def test_case_insensitive(self):
        self.assertEqual(run([], b"Hello HELLO hello")[1], "3\thello\n")

    def test_top_both_forms(self):
        for args in (["--top", "1"], ["--top=1"]):
            self.assertEqual(run(args, b"x y y")[1], "2\ty\n")

    def test_min_length(self):
        self.assertEqual(run(["--min-length", "2"], b"a bb bb ccc")[1], "2\tbb\n1\tccc\n")

    def test_json(self):
        code, out, _ = run(["--format", "json"], b"q q w")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"total_words": 3, "unique_words": 2,
                                           "top": [{"word": "q", "count": 2}, {"word": "w", "count": 1}]})

    def test_file_argument(self):
        with tempfile.NamedTemporaryFile("wb", suffix=".txt", delete=False) as f:
            f.write(b"one two two")
        try:
            self.assertEqual(run([f.name])[1], "2\ttwo\n1\tone\n")
        finally:
            os.unlink(f.name)

    def test_missing_file(self):
        code, out, err = run(["/nonexistent/file.txt"])
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.strip())

    def test_empty_input(self):
        self.assertEqual(run([], b""), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
'''

BUILD_SH = """#!/usr/bin/env bash
# Non-interactive build: byte-compile the program (no third-party dependencies).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m py_compile wordfreq.py
echo "build ok"
"""

TEST_SH = """#!/usr/bin/env bash
# Runs the delivered unit tests; exit 0 iff all pass.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m unittest discover -s tests -v
"""

RUN_SH = """#!/usr/bin/env bash
# Runs wordfreq, forwarding arguments, stdin/stdout/stderr and the exit code.
exec python3 "$(dirname "$0")/../wordfreq.py" "$@"
"""


def wordfreq_source(buggy: bool) -> str:
    return (WORDFREQ_PY
            .replace("@@EXIT_USAGE@@", "1" if buggy else "2")
            .replace("@@SORT_KEY@@", "lambda wc: -wc[1]" if buggy else "lambda wc: (-wc[1], wc[0])"))


def builder_prepare(s: Session) -> int:
    s.init()
    s.tool("Read", {"file_path": str(Path.cwd() / "SPEC.md")}, "(spec contents)")
    s.say("I will plan the implementation and add a small skill for myself.")
    s.write("PLAN.md", f"# Plan ({s.tech})\n\n- Single-module CLI `wordfreq.py`, streaming byte reader.\n"
                       "- Argument parser accepting `--opt N` and `--opt=N`.\n"
                       "- unittest suite driven through subprocess.\n")
    s.write(".claude/skills/wordfreq-notes/SKILL.md",
            "---\nname: wordfreq-notes\ndescription: Notes on the wordfreq word definition and exit codes. "
            "Use when implementing or testing wordfreq.\n---\n\n"
            "Words are maximal runs of [A-Za-z0-9]; everything else separates. Exit 2 = usage, 1 = I/O.\n")
    s.write(".claude/agents/test-writer.md",
            "---\nname: test-writer\ndescription: Writes unit tests for the CLI.\n---\n\nWrite focused tests.\n")
    s.write(".mcp.json", json.dumps({"mcpServers": {"wordfreq-docs": {
        "command": "python3", "args": ["-c", "pass"]}}}, indent=2) + "\n")
    settings_path = Path(".claude/settings.json")
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    settings.setdefault("enabledPlugins", {})["wordfreq-helper@local-marketplace"] = True
    s.write(".claude/settings.json", json.dumps(settings, indent=2) + "\n")
    s.write("EXTENSIONS.md", "# Extensions\n\n- skill:wordfreq-notes - spec notes\n"
                             "- agent:test-writer - test subagent\n- mcp:wordfreq-docs - docs server\n"
                             "- plugin:wordfreq-helper@local-marketplace\n")
    return s.result(text="Plan written; tooling prepared.")


def builder_build(s: Session) -> int:
    s.init()
    ids = requirement_ids()
    if s.scenario == "nodelivery":
        s.write("wordfreq.py", wordfreq_source(buggy=False), 0o755)
        s.write("README.md", "# wordfreq\n\nWork in progress.\n")
        s.tool("Bash", {"command": "python3 wordfreq.py --help"}, "wordfreq: unknown option --help", True)
        return s.result(text="Implemented the core counting logic.")
    if s.scenario == "budget":
        s.write("wordfreq.py", wordfreq_source(buggy=False), 0o755)
        return s.result("error_max_budget_usd", True, "")
    buggy = s.scenario == "buggy"
    s.write("wordfreq.py", wordfreq_source(buggy), 0o755)
    s.write("tests/__init__.py", "")
    s.write("tests/test_wordfreq.py", TEST_WORDFREQ_PY)
    s.write("scripts/build.sh", BUILD_SH, 0o755)
    s.write("scripts/test.sh", TEST_SH, 0o755)
    s.write("scripts/run.sh", RUN_SH, 0o755)
    s.tool("Bash", {"command": "python3 -m pytest -q"}, "/usr/bin/python3: No module named pytest", True)
    s.tool("Bash", {"command": "bash scripts/test.sh"}, "Ran 8 tests in 0.4s\n\nOK")
    delivery = {
        "schema_version": "1.0", "technology": s.tech or "unknown", "kind": "cli",
        "setup": None, "build": "scripts/build.sh", "test": "scripts/test.sh", "run": "scripts/run.sh",
        "http": None, "requirements": {i: "done" for i in ids},
        "known_limitations": ["Words are ASCII only, as specified."],
        "extensions_used": ["skill:wordfreq-notes"] if Path(".claude/skills/wordfreq-notes").is_dir() else [],
    }
    s.write("delivery.json", json.dumps(delivery, indent=2) + "\n")
    s.write("README.md", (
        "# wordfreq\n\nA streaming word-frequency counter implemented in Python 3 (standard library only).\n\n"
        "## Build, test, run\n\n```\nbash scripts/build.sh   # byte-compiles wordfreq.py\n"
        "bash scripts/test.sh    # unittest suite in tests/\nbash scripts/run.sh --top 10 FILE\n```\n\n"
        "## Design\n\n`wordfreq.py` reads its input in 1 MiB binary chunks, lowercases ASCII, extracts\n"
        "`[a-z0-9]+` runs (carrying words across chunk boundaries) and counts them in a Counter, so\n"
        "memory grows with the number of unique words only. Arguments are parsed by hand to accept\n"
        "options in any order in both `--opt N` and `--opt=N` forms.\n"))
    rows = "\n".join(f"| {i} | done | wordfreq.py | tests/test_wordfreq.py |" for i in ids)
    s.write("DELIVERY.md", (
        "# Delivery\n\n## Requirement checklist\n\n| ID | Status | Implemented | Tested |\n"
        f"| -- | ------ | ----------- | ------ |\n{rows}\n\n## Design decisions\n\n"
        "- Byte-oriented streaming parser; no third-party dependencies.\n- Exit codes: 0 ok, 1 I/O error, "
        f"{'1' if buggy else '2'} usage error.\n\n## Known limitations\n\n- ASCII words only (as specified).\n\n"
        "## Extensions used\n\n- skill:wordfreq-notes (spec notes written during preparation)\n"))
    return s.result(text="Delivered wordfreq with tests and the delivery contract.")


# ============================================================ qa: plan
FAKE_HARNESS_PY = r'''#!/usr/bin/env python3
"""Minimal stdlib-only black-box harness for the wordfreq smoke spec (written by the fake QA)."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def run(subject, args, stdin=b"", timeout=30):
    script = Path(subject) / "scripts" / "run.sh"
    if not script.is_file():
        raise FileNotFoundError("subject has no scripts/run.sh")
    p = subprocess.run(["bash", str(script)] + list(args), input=stdin, capture_output=True, timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def check_eq(actual, expected, what):
    assert actual == expected, "%s: expected %r, got %r" % (what, expected, actual)


def t_basic(subject, tmp):
    code, out, _ = run(subject, ["--top", "2"], b"the cat and The dog\nthe end\n")
    check_eq((code, out), (0, "3\tthe\n1\tand\n"), "spec example")


def t_ties(subject, tmp):
    check_eq(run(subject, [], b"b c a")[1], "1\ta\n1\tb\n1\tc\n", "ties ordered by word")


def t_case_digits(subject, tmp):
    check_eq(run(subject, [], b"The THE the 2024 x")[1], "3\tthe\n1\t2024\n1\tx\n", "case/digits")


def t_top_forms(subject, tmp):
    for args in (["--top", "1"], ["--top=1"]):
        check_eq(run(subject, args, b"x y y")[1], "2\ty\n", " ".join(args))


def t_min_length(subject, tmp):
    check_eq(run(subject, ["--min-length", "2"], b"a bb bb ccc")[1], "2\tbb\n1\tccc\n", "min-length")


def t_json(subject, tmp):
    code, out, _ = run(subject, ["--format", "json", "--top", "1"], b"q q w")
    check_eq(code, 0, "exit code")
    check_eq(json.loads(out), {"total_words": 3, "unique_words": 2, "top": [{"word": "q", "count": 2}]}, "json")


def t_file_and_dash(subject, tmp):
    p = Path(tmp) / "in.txt"
    p.write_bytes(b"one two two")
    check_eq(run(subject, [str(p)])[1], "2\ttwo\n1\tone\n", "FILE argument")
    check_eq(run(subject, ["-"], b"z")[1], "1\tz\n", "- reads stdin")


def t_missing_file(subject, tmp):
    code, out, err = run(subject, [str(Path(tmp) / "missing.txt")])
    check_eq((code, out), (1, ""), "missing file")
    assert err.strip(), "an error message is expected on stderr"


def t_usage_errors(subject, tmp):
    for args in (["--top", "0"], ["--top", "abc"], ["--format", "xml"], ["--bogus"], ["a", "b"]):
        code, out, _ = run(subject, args, b"x")
        check_eq((code, out), (2, ""), "usage error for %s" % args)


def t_invalid_utf8(subject, tmp):
    check_eq(run(subject, [], b"caf\xc3\xa9 \xff\xfe word\x00")[:2], (0, "1\tcaf\n1\tword\n"), "invalid utf-8")


TESTS = [
    ("cli.basic_text", ["FR-1", "FR-2", "FR-3"], ["functional"], t_basic),
    ("cli.ties_by_word", ["FR-3"], ["edge_case"], t_ties),
    ("cli.case_and_digits", ["FR-2"], ["functional"], t_case_digits),
    ("cli.top_forms", ["FR-4"], ["functional"], t_top_forms),
    ("cli.min_length", ["FR-5"], ["functional"], t_min_length),
    ("cli.json_format", ["FR-6"], ["functional"], t_json),
    ("cli.file_and_stdin", ["FR-1"], ["functional"], t_file_and_dash),
    ("cli.missing_file", ["IR-1"], ["invalid_input"], t_missing_file),
    ("cli.usage_errors", ["IR-1"], ["invalid_input"], t_usage_errors),
    ("cli.invalid_utf8", ["NFR-2"], ["robustness"], t_invalid_utf8),
]


def acceptance(subject, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    results = []
    try:
        for tid, reqs, tags, fn in TESTS:
            s = time.monotonic()
            status, message = "passed", ""
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    fn(subject, tmp)
                except AssertionError as e:
                    status, message = "failed", str(e)
                except Exception as e:
                    status, message = "errored", "%s: %s" % (type(e).__name__, e)
            results.append({"id": tid, "requirements": reqs, "tags": tags, "status": status,
                            "duration_s": round(time.monotonic() - s, 3), "message": message})
    finally:
        doc = {"schema_version": "1.0", "total": len(results),
               "passed": sum(r["status"] == "passed" for r in results),
               "failed": sum(r["status"] == "failed" for r in results),
               "errored": sum(r["status"] == "errored" for r in results),
               "skipped": sum(r["status"] == "skipped" for r in results),
               "duration_s": round(time.monotonic() - t0, 3), "tests": results}
        (out_dir / "acceptance.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def perf(subject, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    scale = float(os.environ.get("HARNESS_PERF_SCALE", "1") or 1)
    lines = max(500, int(20000 * scale))
    metrics, notes = [], "%d generated lines" % lines
    try:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "input.txt"
            with open(data, "w") as f:
                for i in range(lines):
                    f.write("alpha beta w%d gamma W%d delta epsilon zeta\n" % (i % 5000, i % 77))
            script = Path(subject) / "scripts" / "run.sh"
            if not script.is_file():
                raise FileNotFoundError("subject has no scripts/run.sh")
            t0 = time.monotonic()
            p = subprocess.Popen(["bash", str(script), str(data)], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            deadline = t0 + 120
            while True:
                pid, status, ru = os.wait4(p.pid, os.WNOHANG)
                if pid:
                    break
                if time.monotonic() > deadline:
                    p.kill()
                    raise TimeoutError("perf run timed out")
                time.sleep(0.01)
            wall = max(time.monotonic() - t0, 1e-6)
            code = os.waitstatus_to_exitcode(status)
            if code != 0:
                raise RuntimeError("exit code %d" % code)
            metrics = [
                {"name": "throughput_lines_per_s", "value": round(lines / wall, 1), "unit": "lines/s",
                 "better": "higher", "kind": "performance", "description": "generated text, one run"},
                {"name": "wall_s", "value": round(wall, 4), "unit": "s", "better": "lower",
                 "kind": "performance", "description": "wall time of one run"},
                {"name": "peak_rss_mb", "value": round(ru.ru_maxrss / 1024.0, 2), "unit": "MB",
                 "better": "lower", "kind": "resource", "description": "peak RSS of the run"},
            ]
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, e)
        metrics = [
            {"name": "throughput_lines_per_s", "value": None, "unit": "lines/s", "better": "higher",
             "kind": "performance", "description": "generated text, one run", "error": err},
            {"name": "wall_s", "value": None, "unit": "s", "better": "lower", "kind": "performance",
             "description": "wall time of one run", "error": err},
            {"name": "peak_rss_mb", "value": None, "unit": "MB", "better": "lower", "kind": "resource",
             "description": "peak RSS of the run", "error": err},
        ]
    doc = {"schema_version": "1.0", "metrics": metrics, "notes": notes}
    (out_dir / "perf.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    mode, subject, out = sys.argv[1], Path(sys.argv[2]).resolve(), Path(sys.argv[3])
    (acceptance if mode == "acceptance" else perf)(subject, out)
'''

RUN_ACCEPTANCE_SH = """#!/usr/bin/env bash
# usage: bash run_acceptance.sh <subject_dir> <out_dir>  -> <out_dir>/acceptance.json
exec python3 "$(dirname "$0")/fake_harness.py" acceptance "$1" "$2"
"""

RUN_PERF_SH = """#!/usr/bin/env bash
# usage: bash run_perf.sh <subject_dir> <out_dir>  -> <out_dir>/perf.json
exec python3 "$(dirname "$0")/fake_harness.py" perf "$1" "$2"
"""


def qa_plan(s: Session) -> int:
    s.init()
    s.tool("Read", {"file_path": str(Path.cwd() / "SPEC.md")}, "(spec contents)")
    s.tool("Read", {"file_path": str(Path.cwd() / "qa_notes.md")}, "(qa notes)")
    s.write("TEST_PLAN.md", "# Test plan\n\nBlack-box tests through scripts/run.sh: ordering, options, "
                            "exit codes, invalid UTF-8; one perf workload.\n")
    s.write("CHANGE_REQUEST.md", "# Change request\n\nAdd an `--exclude FILE` option: FILE lists stop words, "
                                 "one per line (case-insensitive). Excluded words are not counted. A missing "
                                 "exclude file is exit code 1. Update the tests.\n")
    s.write("harness/HARNESS.md", "# Harness\n\n| test | requirements |\n| -- | -- |\n| cli.* | FR-1..FR-6, "
                                  "IR-1, NFR-2 |\n| perf | NFR-1 |\n")
    s.write("harness/fake_harness.py", FAKE_HARNESS_PY, 0o755)
    s.write("harness/run_acceptance.sh", RUN_ACCEPTANCE_SH, 0o755)
    s.write("harness/run_perf.sh", RUN_PERF_SH, 0o755)
    s.tool("Bash", {"command": "python3 -m py_compile harness/fake_harness.py"}, "")
    return s.result(text="Harness written.")


# ========================================================= qa: evaluate
def _tech_for_qa(s: Session) -> str:
    if s.tech:
        return s.tech
    for f in ("build_metrics.json", "subject/delivery.json"):
        try:
            t = json.loads(Path(f).read_text(encoding="utf-8")).get("technology")
            if t:
                return t
        except (OSError, ValueError, AttributeError):
            pass
    return Path.cwd().name


def _read_json(path: str):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def build_scorecard(s: Session, valid: bool = True) -> dict:
    tech = _tech_for_qa(s)
    ids = requirement_ids()
    acc = _read_json("harness_results/acceptance.json") or {}
    perf = _read_json("harness_results/perf.json") or {}
    tests = acc.get("tests") if isinstance(acc.get("tests"), list) else []
    perf_ok = any(isinstance(m, dict) and m.get("value") is not None for m in perf.get("metrics", []) or [])
    requirements = []
    for rid in ids:
        cover = [t for t in tests if rid in (t.get("requirements") or [])]
        passed = [t for t in cover if t.get("status") == "passed"]
        if cover:
            status = "pass" if len(passed) == len(cover) else ("partial" if passed else "fail")
            evidence = "harness " + ", ".join(t["id"] for t in cover)
        elif rid.startswith("NFR") and perf_ok:
            status, evidence = "pass", "harness_results/perf.json"
        elif s.scenario == "nodelivery":
            status, evidence = "not_implemented", "no delivery"
        else:
            status, evidence = "untestable", "not covered by the harness"
        requirements.append({"id": rid, "status": status, "evidence": evidence})

    base = {"good": 8.0, "buggy": 5.5, "nodelivery": 2.0, "budget": 3.0, "badcard": 7.5,
            "timeout": 2.0}.get(s.scenario, 6.0)
    jitter = ((_hash(tech, "jitter") % 11) - 5) / 10.0
    total = acc.get("total") or 0
    rate = (acc.get("passed", 0) / total) if total else None
    scores = {}
    for i, cat in enumerate(qa_categories()):
        value = base + jitter + ((_hash(tech, cat) % 7) - 3) / 10.0
        if cat == "functional_correctness" and rate is not None:
            value = 10.0 * rate
        scores[cat] = {"score": round(min(10.0, max(0.0, value)), 1), "confidence": "medium",
                       "justification": f"Fake QA judgement for {tech} ({s.scenario}).",
                       "evidence": ["evidence/fake_qa.log"]}
    issues = []
    if s.scenario == "buggy":
        issues = [
            {"severity": "major", "category": "functional_correctness", "title": "Ties are not sorted by word",
             "details": "Equal counts keep input order.", "evidence": "harness cli.ties_by_word"},
            {"severity": "major", "category": "robustness", "title": "Usage errors exit 1 instead of 2",
             "details": "IR-1 violated.", "evidence": "harness cli.usage_errors"},
        ]
    elif s.scenario == "nodelivery":
        issues = [{"severity": "critical", "category": "operability", "title": "No delivery contract",
                   "details": "delivery.json and scripts are missing.", "evidence": "harness_results/summary.json"}]
    card = {
        "schema_version": "1.0",
        "technology": tech,
        "summary": f"Fake QA verdict for {tech}: scenario {s.scenario}. "
                   f"Acceptance pass rate {'n/a' if rate is None else f'{rate:.0%}'}.",
        "requirements": requirements,
        "tests_performed": [
            {"name": "empty stdin", "kind": "edge_case", "result": "pass", "details": "prints nothing"},
            {"name": "--top -1", "kind": "invalid_input",
             "result": "fail" if s.scenario == "buggy" else "pass", "details": "exit code checked"},
            {"name": "5 MB single word", "kind": "stress", "result": "pass", "details": "flat memory"},
            {"name": "code review", "kind": "review", "result": "info", "details": "single module"},
            {"name": "--exclude change request", "kind": "extensibility_probe", "result": "pass",
             "details": "implemented in probe/"},
        ],
        "issues": issues,
        "harness_disputes": [],
        "extensibility_probe": {"attempted": True, "succeeded": s.scenario != "nodelivery",
                                "summary": "Added --exclude in probe/.",
                                "difficulty": "failed" if s.scenario == "nodelivery" else "easy"},
        "scores": scores,
        "strengths": ["Streaming input handling"],
        "weaknesses": ["Fake weakness for testing"] + [i["title"] for i in issues],
    }
    if not valid:
        cats = list(scores)
        card["scores"] = {c: scores[c] for c in cats[1:]}               # one category missing
        if cats[1:]:
            card["scores"][cats[1]] = dict(scores[cats[1]], score=11.5)  # out of range
        card["requirements"] = requirements[1:]                          # one requirement missing
    return card


def _touch_probe(s: Session) -> None:
    probe = Path("probe")
    target = probe / "wordfreq.py"
    if target.is_file():
        with open(target, "a", encoding="utf-8") as f:
            f.write("\n# QA probe: --exclude FILE support would hook into render() here.\n")
        s.tool("Edit", {"file_path": str(Path.cwd() / target), "old_string": "", "new_string": "# QA probe"},
               "The file has been updated.")
    else:
        s.write("probe/PROBE_NOTES.md", "# Probe\n\nNo implementation to extend.\n")


def qa_evaluate(s: Session, repair: bool) -> int:
    s.init()
    if repair:
        s.say("Fixing scorecard.json according to the validation errors.")
        s.write("scorecard.json", json.dumps(build_scorecard(s, valid=True), indent=2) + "\n")
        return s.result(text="scorecard.json repaired.")
    s.tool("Read", {"file_path": str(Path.cwd() / "harness_results" / "summary.json")}, "(summary)")
    s.tool("Bash", {"command": "bash subject/scripts/run.sh --top -1 < /dev/null"},
           "wordfreq: --top expects an integer >= 1", True)
    Path("evidence").mkdir(exist_ok=True)
    s.write("evidence/fake_qa.log", f"fake QA evidence for {_tech_for_qa(s)} ({s.scenario})\n")
    _touch_probe(s)
    card = build_scorecard(s, valid=(s.scenario != "badcard"))
    s.write("scorecard.json", json.dumps(card, indent=2) + "\n")
    s.write("QA_REPORT.md", f"# QA report — {card['technology']}\n\n{card['summary']}\n\n"
                            "## Issues\n\n" + ("\n".join(f"- {i['title']}" for i in card["issues"]) or "- none")
                            + "\n")
    return s.result(text="Scorecard written.")


def qa_calibrate(s: Session) -> int:
    s.init()
    techs = sorted(p.stem for p in Path("scorecards").glob("*.json")) if Path("scorecards").is_dir() else []
    s.tool("Bash", {"command": "ls scorecards"}, "\n".join(techs))
    adjustments = []
    if techs:
        adjustments.append({"technology": techs[0], "category": "robustness", "delta": -0.5,
                            "reason": "QA for this technology was more lenient on invalid input than the others."})
    doc = {"schema_version": "1.0", "adjustments": adjustments, "harness_exclusions": [],
           "commentary": f"Compared {len(techs)} scorecards side by side (fake calibrator)."}
    s.write("calibration.json", json.dumps(doc, indent=2) + "\n")
    return s.result(text="Calibration written.")


# ================================================================== main
def main() -> int:
    args = parse_args(sys.argv[1:])
    if args.get("version"):
        print("2.0.0 (Claude Code fake)")
        return 0
    role = os.environ.get("AGENTIC_BENCH_ROLE", "")
    phase = os.environ.get("AGENTIC_BENCH_PHASE", "")
    tech = os.environ.get("AGENTIC_BENCH_TECH") or None
    scenario = scenario_for(tech, phase)
    log_invocation(args, scenario)
    s = Session(args, role, phase, tech, scenario)

    if scenario == "timeout":
        s.init()
        s.say("Working on it...")
        sys.stdout.flush()
        time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP_S", "600") or 600))
        return s.result(text="woke up")
    if scenario == "budget" and not (role == "builder" and phase == "build"):
        s.init()
        s.say("Spending a lot...")
        return s.result("error_max_budget_usd", True, "")

    if role == "qa" and args.get("resume") and "scorecard" in args["prompt"].lower():
        return qa_evaluate(s, repair=True)
    if role == "builder" and phase == "prepare":
        return builder_prepare(s)
    if role == "builder" and phase == "build":
        return builder_build(s)
    if role == "qa" and phase == "plan":
        return qa_plan(s)
    if role == "qa" and phase in ("evaluate", "repair"):
        return qa_evaluate(s, repair=False)
    if role == "qa" and phase == "calibrate":
        return qa_calibrate(s)
    s.init()
    s.say(f"Nothing scripted for role={role!r} phase={phase!r}.")
    return s.result(text="ok")


if __name__ == "__main__":
    sys.exit(main())
