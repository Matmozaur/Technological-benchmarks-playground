"""Token usage and list-price cost of a builder, from its Claude Code transcript.

The completion notice's `total_tokens` is only the size of the subagent's context at
its last request. What a build used is the sum over every request, because each one
reads the context again (mostly from the prompt cache, at a fraction of the price).
Claude Code keeps one transcript per subagent, `projects/*/<session>/subagents/
agent-<id>.jsonl`, plus `agent-<id>.meta.json`; both are only read here.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import util
from .config import get

KINDS = ("input", "cache_write", "cache_read", "output")


def transcripts_root(cfg: dict) -> Path:
    configured = get(cfg, "paths.transcripts_dir", "")
    if configured:
        return Path(configured).expanduser()
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser() / "projects"


def _lines(path: Path) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:      # a cut-off last line
                    continue
                if isinstance(d, dict):
                    out.append(d)
    except OSError:
        pass
    return out


def _message(entry: dict) -> dict:
    m = entry.get("message")
    return m if isinstance(m, dict) else {}


def _blocks(entry: dict) -> list[dict]:
    c = _message(entry).get("content")
    if isinstance(c, str):
        return [{"type": "text", "text": c}]
    return [b for b in c if isinstance(b, dict)] if isinstance(c, list) else []


def _start(path: Path) -> tuple[str, str]:
    """(first line of the prompt, timestamp) of a subagent. Attachments may come before the prompt."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("type") == "user":
                    text = "".join(str(b.get("text", "")) for b in _blocks(d))
                    return text.split("\n", 1)[0].strip(), str(d.get("timestamp", ""))
    except OSError:
        pass
    return "", ""


def find_builder(root: Path, run_id: str, tech: str) -> Path | None:
    """The transcript of the builder of `tech`. A resumed session copies its subagents'
    transcripts, so the same agent can appear more than once: take the most complete copy.
    If a builder was started again, the latest start counts."""
    workspace = f"/{run_id}/builds/{tech}/workspace"    # the prefix differs inside the container
    found = []
    for p in root.glob("*/*/subagents/agent-*.jsonl"):
        meta = util.read_json(p.with_name(p.stem + ".meta.json")) or {}
        if meta.get("agentType", "bench-builder") != "bench-builder":
            continue
        prompt, started = _start(p)
        if prompt.startswith("WORKSPACE: ") and prompt.endswith(workspace):
            found.append((started, p.stat().st_size, p))
    return max(found)[2] if found else None


def _with_helpers(transcript: Path) -> list[list[dict]]:
    """The builder's transcript and those of the subagents it started, at any depth."""
    metas = {}
    for m in transcript.parent.glob("agent-*.meta.json"):
        tool_use = (util.read_json(m) or {}).get("toolUseId")
        if tool_use:
            metas[tool_use] = m.with_name(m.name.removesuffix(".meta.json") + ".jsonl")
    out, todo, seen = [], [transcript], {transcript}
    while todo:
        entries = _lines(todo.pop())
        out.append(entries)
        for d in entries:
            for b in _blocks(d):
                child = metas.get(b.get("id")) if b.get("type") == "tool_use" else None
                if child and child not in seen:
                    seen.add(child)
                    todo.append(child)
    return out


def _price(prices: dict, model: str, prompt_tokens: int) -> dict | None:
    p = prices.get(model) or prices.get(re.sub(r"-\d{8}$", "", model))
    if p and prompt_tokens > p.get("long_prompt_over", float("inf")):
        return p["long_prompt"]
    return p


def measure(cfg: dict, run_id: str, tech: str) -> dict | None:
    """{"requests", "helpers", "input", "cache_write", "cache_read", "output", "total",
    "cost_usd"} of one build, or None without a transcript. `cost_usd` is null when a
    model has no entry in config.toml [prices]."""
    transcript = find_builder(transcripts_root(cfg), run_id, tech)
    if transcript is None:
        return None
    agents = _with_helpers(transcript)
    requests: dict[str, dict] = {}      # one request is logged once per content block: keep the last
    for entries in agents:
        for d in entries:
            m = _message(d)
            if d.get("type") == "assistant" and isinstance(m.get("usage"), dict) and m.get("model") != "<synthetic>":
                requests[str(m.get("id") or d.get("uuid"))] = m
    if not requests:
        return None
    prices = get(cfg, "prices", {})
    total = dict.fromkeys(KINDS, 0)
    cost: float | None = 0.0
    for m in requests.values():
        u = m["usage"]
        n = {"input": u.get("input_tokens") or 0, "cache_write": u.get("cache_creation_input_tokens") or 0,
             "cache_read": u.get("cache_read_input_tokens") or 0, "output": u.get("output_tokens") or 0}
        for k in KINDS:
            total[k] += n[k]
        p = _price(prices, str(m.get("model")), n["input"] + n["cache_write"] + n["cache_read"])
        if p is None or cost is None:
            cost = None
            continue
        hour = min((u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0, n["cache_write"])
        cost += (n["input"] * p["input"] + (n["cache_write"] - hour) * p["cache_write"] + hour * p["cache_write_1h"]
                 + n["cache_read"] * p["cache_read"] + n["output"] * p["output"]) / 1e6
    return {"requests": len(requests), "helpers": len(agents) - 1, **total, "total": sum(total.values()),
            "cost_usd": None if cost is None else round(cost, 4)}
