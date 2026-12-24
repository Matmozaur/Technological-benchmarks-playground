"""Headless `claude -p` sessions and stream-json parsing (docs/ARCHITECTURE.md §4.4, §5).

`run_claude()` launches one agent session inside a sandbox, streams the raw
stream-json transcript to disk while parsing it, and returns PhaseMetrics.
"""
from __future__ import annotations

import json
import shlex
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

from . import util
from .config import get

USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
RESULT_TEXT_LIMIT = 4000


# ===================================================================== argv
def _bin_argv(cfg: dict) -> list[str]:
    b = get(cfg, "claude.bin", "claude")
    if isinstance(b, (list, tuple)):
        return [str(x) for x in b]
    return [str(b)]


def _extra_args(cfg: dict) -> list[str]:
    extra = get(cfg, "claude.extra_args", []) or []
    if isinstance(extra, str):
        return shlex.split(extra)
    return [str(x) for x in extra]


def _fmt_number(x: Any) -> str:
    try:
        return format(float(x), "g")
    except (TypeError, ValueError):
        return str(x)


def build_argv(cfg: dict, *, prompt: str, model: str, plugin_dir: str, max_turns: int, max_budget_usd: float,
               session_id: str | None, resume: str | None, effort: str, mcp_config: str | None,
               mode: str) -> list[str]:
    """The common `claude` command line of ARCHITECTURE.md §5. `resume` wins over `session_id`."""
    if prompt.startswith("-"):
        prompt = "\n" + prompt          # never let the prompt parse as an option
    argv = _bin_argv(cfg) + [
        "-p", prompt,
        "--model", str(model),
        "--output-format", "stream-json", "--verbose",
        "--permission-mode", "bypassPermissions",
        "--max-turns", str(int(max_turns)),
        "--max-budget-usd", _fmt_number(max_budget_usd),
        "--plugin-dir", str(plugin_dir),
        "--strict-mcp-config",
    ]
    if mcp_config:
        argv += ["--mcp-config", str(mcp_config)]
    if effort:
        argv += ["--effort", str(effort)]
    if mode == "local":
        argv += ["--setting-sources", str(get(cfg, "sandbox.local_setting_sources", "project,local"))]
    if resume:
        argv += ["--resume", str(resume)]
    elif session_id:
        argv += ["--session-id", str(session_id)]
    return argv + _extra_args(cfg)


# ================================================================== parsing
def _int(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return 0


def _float(v: Any) -> float:
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


class StreamParser:
    """Incremental parser of Claude Code `--output-format stream-json` lines."""

    def __init__(self) -> None:
        self.tool_calls: dict[str, int] = {}
        self.tool_results = 0
        self.tool_errors = 0
        self.assistant_messages = 0
        self.assistant_ids: set[str] = set()
        self.msg_usage: dict[str, dict] = {}      # message id -> last usage seen (fallback accounting)
        self.result: dict | None = None
        self.init: dict | None = None
        self.session_id: str | None = None
        self.lines = 0
        self.malformed = 0

    def feed(self, line: str) -> None:
        line = line.strip()
        if not line:
            return
        self.lines += 1
        try:
            msg = json.loads(line)
        except ValueError:
            self.malformed += 1
            return
        if not isinstance(msg, dict):
            self.malformed += 1
            return
        mtype = msg.get("type")
        if isinstance(msg.get("session_id"), str) and msg["session_id"]:
            self.session_id = msg["session_id"]
        if mtype == "system" and msg.get("subtype") == "init":
            self.init = msg
        elif mtype == "assistant":
            self._assistant(msg)
        elif mtype == "user":
            self._user(msg)
        elif mtype == "result":
            self.result = msg

    def _content(self, msg: dict) -> list:
        inner = msg.get("message")
        content = inner.get("content") if isinstance(inner, dict) else None
        return content if isinstance(content, list) else []

    def _assistant(self, msg: dict) -> None:
        inner = msg.get("message") if isinstance(msg.get("message"), dict) else {}
        mid = inner.get("id")
        top_level = not msg.get("parent_tool_use_id")
        if top_level:
            if isinstance(mid, str) and mid:
                if mid not in self.assistant_ids:
                    self.assistant_ids.add(mid)
                    self.assistant_messages += 1
            else:
                self.assistant_messages += 1
        usage = inner.get("usage")
        if isinstance(usage, dict):
            key = mid if isinstance(mid, str) and mid else f"_anon{len(self.msg_usage)}"
            self.msg_usage[key] = usage
        for block in self._content(msg):
            if isinstance(block, dict) and block.get("type") == "tool_use":
                name = str(block.get("name") or "unknown")
                self.tool_calls[name] = self.tool_calls.get(name, 0) + 1

    def _user(self, msg: dict) -> None:
        for block in self._content(msg):
            if isinstance(block, dict) and block.get("type") == "tool_result":
                self.tool_results += 1
                if block.get("is_error") is True:
                    self.tool_errors += 1

    def metrics(self) -> dict:
        r = self.result
        if r is not None:
            usage_src = r.get("usage") if isinstance(r.get("usage"), dict) else {}
            usage = {k: _int(usage_src.get(k)) for k in USAGE_KEYS}
            usage_source = "result"
            denials = r.get("permission_denials")
            n_denials = len(denials) if isinstance(denials, list) else _int(denials)
            num_turns = _int(r.get("num_turns")) if r.get("num_turns") is not None else self.assistant_messages
            model_usage = r.get("modelUsage") if isinstance(r.get("modelUsage"), dict) else {}
            result_text = r.get("result") if isinstance(r.get("result"), str) else ""
            out = {
                "session_id": r.get("session_id") or self.session_id,
                "subtype": str(r.get("subtype") or "unknown"),
                "is_error": bool(r.get("is_error", False)),
                "duration_ms": _int(r.get("duration_ms")),
                "duration_api_ms": _int(r.get("duration_api_ms")),
                "num_turns": num_turns,
                "total_cost_usd": _float(r.get("total_cost_usd")),
                "usage": usage,
                "model_usage": model_usage,
                "permission_denials": n_denials,
                "result_text": util.truncate(result_text, RESULT_TEXT_LIMIT),
            }
        else:
            # No result message (crash / kill): estimate usage from the assistant messages.
            usage = {k: sum(_int(u.get(k)) for u in self.msg_usage.values()) for k in USAGE_KEYS}
            usage_source = "assistant_messages" if self.msg_usage else "none"
            out = {
                "session_id": self.session_id,
                "subtype": "no_result",
                "is_error": True,
                "duration_ms": 0,
                "duration_api_ms": 0,
                "num_turns": self.assistant_messages,
                "total_cost_usd": 0.0,
                "usage": usage,
                "model_usage": {},
                "permission_denials": 0,
                "result_text": "",
            }
        out.update({
            "tool_calls": dict(sorted(self.tool_calls.items())),
            "tool_results": self.tool_results,
            "tool_errors": self.tool_errors,
            "usage_source": usage_source,
            "session_initialized": self.init is not None,
            "stream_lines": self.lines,
            "malformed_lines": self.malformed,
        })
        return out


def parse_stream(lines: Iterable[str]) -> dict:
    """PhaseMetrics fields derivable from a stream-json transcript."""
    p = StreamParser()
    for line in lines:
        p.feed(line)
    return p.metrics()


# ===================================================================== run
def run_claude(cfg: dict, sandbox: Any, *, prompt: str, role: str, phase: str, model: str, plugin: str,
               max_turns: int, max_budget_usd: float, timeout_s: float, transcript_path: Path,
               tech: str | None = None, session_id: str | None = None, resume: str | None = None,
               effort: str = "", extra_env: dict | None = None, enforce_delivery: bool = False) -> dict:
    """Run one headless Claude Code session in `sandbox`; returns PhaseMetrics (§4.4).

    The raw stream-json is appended to `transcript_path`. In local mode this
    refuses to run unless `sandbox.local_allow_bypass` is true.
    """
    if sandbox.mode == "local" and not get(cfg, "sandbox.local_allow_bypass", False):
        raise RuntimeError(
            "refusing to run Claude Code with bypassPermissions directly on this machine: "
            "local sandbox mode requires sandbox.local_allow_bypass = true "
            "(e.g. --set sandbox.local_allow_bypass=true), or use --sandbox docker")
    sid = resume or session_id or str(uuid.uuid4())
    mcp_host = Path(sandbox.workdir) / ".mcp.json"
    mcp_config = sandbox.path(mcp_host) if mcp_host.is_file() else None
    argv = build_argv(
        cfg, prompt=prompt, model=model, plugin_dir=sandbox.plugin_path(plugin),
        max_turns=max_turns, max_budget_usd=max_budget_usd,
        session_id=None if resume else sid, resume=resume, effort=effort,
        mcp_config=mcp_config, mode=sandbox.mode,
    )
    env = {
        "AGENTIC_BENCH": "1",
        "AGENTIC_BENCH_ROLE": role,
        "AGENTIC_BENCH_PHASE": phase,
        "AGENTIC_BENCH_ENFORCE_DELIVERY": "1" if enforce_delivery else "0",
    }
    if tech:
        env["AGENTIC_BENCH_TECH"] = tech
    env.update({k: str(v) for k, v in (extra_env or {}).items()})

    transcript_path = Path(transcript_path)
    transcript_path.parent.mkdir(parents=True, exist_ok=True)
    parser = StreamParser()
    started_at = util.now_iso()
    t0 = time.monotonic()
    with open(transcript_path, "a", encoding="utf-8") as tf:
        last_flush = [time.monotonic()]

        def on_line(line: str) -> None:
            tf.write(line + "\n")
            now = time.monotonic()
            if now - last_flush[0] > 2.0:
                tf.flush()
                last_flush[0] = now
            parser.feed(line)

        res = sandbox.exec(argv, env=env, timeout_s=timeout_s, on_stdout_line=on_line)
    wall = time.monotonic() - t0

    m = parser.metrics()
    if res.timed_out and parser.result is None:
        m["subtype"] = "timeout"
        m["is_error"] = True
    if parser.result is None and not res.timed_out and res.returncode != 0:
        tail = res.stderr.strip().splitlines()
        m["error"] = (tail[-1] if tail else f"exit code {res.returncode}")[:500]
    metrics = {
        "name": phase,
        "role": role,
        "technology": tech,
        "session_id": m.pop("session_id") or sid,
        "model": model,
        "subtype": m.pop("subtype"),
        "is_error": m.pop("is_error"),
        "exit_code": res.returncode,
        "timed_out": bool(res.timed_out),
        "wall_clock_s": round(wall, 3),
    }
    metrics.update(m)
    metrics["started_at"] = started_at
    metrics["finished_at"] = util.now_iso()
    if mcp_config:
        metrics["mcp_config"] = mcp_config
    return metrics


def sum_phases(phases: list[dict]) -> dict:
    """build.json `totals` (§4.3)."""
    t = {
        "wall_clock_s": 0.0, "duration_api_ms": 0, "num_turns": 0, "total_cost_usd": 0.0,
        "input_tokens": 0, "output_tokens": 0,
        "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
        "tool_calls": 0, "tool_errors": 0, "tool_results": 0,
    }
    for p in phases or []:
        if not isinstance(p, dict):
            continue
        t["wall_clock_s"] += _float(p.get("wall_clock_s"))
        t["duration_api_ms"] += _int(p.get("duration_api_ms"))
        t["num_turns"] += _int(p.get("num_turns"))
        t["total_cost_usd"] += _float(p.get("total_cost_usd"))
        usage = p.get("usage") if isinstance(p.get("usage"), dict) else {}
        for k in USAGE_KEYS:
            t[k] += _int(usage.get(k))
        calls = p.get("tool_calls")
        t["tool_calls"] += sum(_int(v) for v in calls.values()) if isinstance(calls, dict) else _int(calls)
        t["tool_errors"] += _int(p.get("tool_errors"))
        t["tool_results"] += _int(p.get("tool_results"))
    t["wall_clock_s"] = round(t["wall_clock_s"], 3)
    t["total_cost_usd"] = round(t["total_cost_usd"], 6)
    return t
