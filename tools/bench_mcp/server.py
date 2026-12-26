#!/usr/bin/env python3
"""bench-results: a zero-dependency MCP stdio server over this repo's benchmark results.

Speaks JSON-RPC 2.0 over newline-delimited stdin/stdout (the MCP stdio
transport). Read-only: it only reads result files written by the suite runners.

    python3 tools/bench_mcp/server.py          # normally launched by Claude Code via .mcp.json

Repo root = the parent of tools/ (override with BENCH_REPO_ROOT). The agentic
runs directory comes from agentic_dev/config.toml [paths] runs_dir (default
agentic_dev/runs). Logs go to stderr only; stdout carries protocol messages.

Python >= 3.8; TOML files (rubric, agentic config) need Python >= 3.11 (tomllib).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None

SERVER_NAME = "bench-results"
SERVER_VERSION = "1.0.0"
DEFAULT_PROTOCOL = "2025-06-18"
SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

# run ids / technology ids are single path components with a conservative alphabet.
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,127}$")
SEVERITY_ORDER = ("critical", "major", "minor", "info")


def log(msg: str) -> None:
    sys.stderr.write(f"[{SERVER_NAME}] {msg}\n")
    sys.stderr.flush()


class InvalidParams(Exception):
    """Maps to JSON-RPC -32602."""


class ToolError(Exception):
    """A tool ran but could not answer (missing run, missing file...). -> isError result."""


# ---------------------------------------------------------------------------- paths & io

def repo_root() -> Path:
    env = os.environ.get("BENCH_REPO_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parent.parent.parent


def read_json(path: Path):
    """Parsed JSON, or None when the file is missing/unreadable/invalid."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def read_toml(path: Path):
    if tomllib is None or not path.is_file():
        return None
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except (OSError, ValueError):
        return None


def rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(repo_root()))
    except ValueError:
        return str(path)


def mtime_iso(path: Path):
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(path.stat().st_mtime))
    except OSError:
        return None


def agentic_dir() -> Path:
    return repo_root() / "agentic_dev"


def runs_dir() -> Path:
    cfg = read_toml(agentic_dir() / "config.toml") or {}
    configured = (cfg.get("paths") or {}).get("runs_dir") or "runs"
    p = Path(str(configured)).expanduser()
    return (p if p.is_absolute() else agentic_dir() / p).resolve()


def check_id(value, what: str) -> str:
    if not isinstance(value, str) or not ID_RE.match(value) or ".." in value:
        raise InvalidParams(f"invalid {what} {value!r}: must be a single path component "
                            "matching [A-Za-z0-9][A-Za-z0-9._+-]*")
    return value


def within(base: Path, *parts: str) -> Path:
    """base/parts..., guaranteed (after resolving symlinks) to stay inside base."""
    base = base.resolve()
    target = base.joinpath(*parts).resolve()
    if target != base and base not in target.parents:
        raise InvalidParams(f"path {'/'.join(parts)!r} escapes {rel(base)}")
    return target


def run_path(run_id) -> Path:
    run_id = check_id(run_id, "run_id")
    path = within(runs_dir(), run_id)
    if not (path / "run.json").is_file():
        known = list_run_ids()
        hint = f" Known runs: {', '.join(known[-10:])}." if known else " No runs exist yet."
        raise ToolError(f"run {run_id!r} not found in {rel(runs_dir())}.{hint}")
    return path


def list_run_ids():
    root = runs_dir()
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if (p / "run.json").is_file())


def fmt_num(v, digits=2):
    if v is None:
        return "-"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        if isinstance(v, float) and v != v:  # NaN
            return "-"
        return f"{v:.{digits}f}" if isinstance(v, float) else str(v)
    return str(v)


def md_table(headers, rows) -> str:
    out = ["| " + " | ".join(str(h) for h in headers) + " |",
           "| " + " | ".join("---" for _ in headers) + " |"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def tech_ids(run_json) -> list:
    ids = []
    for t in (run_json or {}).get("technologies") or []:
        if isinstance(t, dict) and t.get("id"):
            ids.append(str(t["id"]))
        elif isinstance(t, str):
            ids.append(t)
    return ids


# ---------------------------------------------------------------------------- tools

def tool_list_suites(args):
    root = repo_root()

    def runners_of(d: Path):
        if not (d / "README.md").is_file():
            return []
        return [rel(p) for p in (
            [d / "Makefile"] + sorted(d.glob("bench/run_*.py")) + sorted(d.glob("run_*.py"))
            + sorted(d.glob("*/__main__.py"))) if p.is_file()]

    found = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        if d.name.startswith(".") or d.name in ("tools", "node_modules", "results"):
            continue
        if runners_of(d):
            found.append(d)
        else:  # grouping dir: nested suites, e.g. db/relational, old/REST_API
            found.extend(sorted(c for c in d.iterdir()
                                if c.is_dir() and not c.name.startswith(".") and runners_of(c)))
    suites = []
    for d in found:
        runners = runners_of(d)
        entry = {"name": rel(d), "path": str(d), "readme": rel(d / "README.md"),
                 "runners": runners, "claude_md": (d / "CLAUDE.md").is_file(),
                 "legacy": rel(d).split(os.sep)[0] == "old"}
        results = {}
        res_dir = d / "results"
        if res_dir.is_dir():
            files = sorted(p.name for p in res_dir.iterdir() if p.is_file())
            results = {"dir": rel(res_dir), "files": len(files),
                       "summary_json": "summary.json" in files,
                       "updated": mtime_iso(res_dir / "summary.json") if "summary.json" in files
                       else mtime_iso(res_dir)}
            summary = read_json(res_dir / "summary.json")
            if isinstance(summary, dict):
                results["generated"] = summary.get("generated")
                results["tasks"] = sorted((summary.get("results") or {}).keys())
        if d.resolve() == agentic_dir().resolve():
            ids = list_run_ids()
            scored = [r for r in ids if (runs_dir() / r / "scores.json").is_file()]
            results = {"runs_dir": rel(runs_dir()), "runs": len(ids), "scored_runs": len(scored),
                       "latest_run": ids[-1] if ids else None}
        entry["results"] = results or None
        suites.append(entry)

    lines = [f"Suites in {root}:"]
    for s in suites:
        r = s["results"]
        if not r:
            res_txt = "no results yet"
        elif "runs" in r:
            res_txt = f"{r['runs']} run(s), {r['scored_runs']} scored, latest {r['latest_run'] or '-'}"
        else:
            res_txt = (f"{r['files']} result file(s)"
                       + (f", summary.json generated {r.get('generated') or r.get('updated')}"
                          if r.get("summary_json") else ""))
        flags = " (legacy)" if s["legacy"] else ""
        lines.append(f"- {s['name']}{flags}: runners {', '.join(s['runners'])}; "
                     f"CLAUDE.md {'yes' if s['claude_md'] else 'no'}; {res_txt}")
    if not suites:
        lines.append("(none found)")
    return "\n".join(lines), {"repo_root": str(root), "suites": suites}


def tool_core_language_results(args):
    task = args.get("task")
    path = repo_root() / "core_language" / "results" / "summary.json"
    summary = read_json(path)
    if not isinstance(summary, dict) or not isinstance(summary.get("results"), dict):
        msg = (f"No core_language results yet ({rel(path)} is missing or unreadable). "
               "Produce them with `cd core_language && make build && make bench` "
               "(Docker) or `make local-build && make local-run` (host toolchains).")
        return msg, {"available": False, "path": str(path)}
    results = summary["results"]
    labels = list(results)
    if task:
        # exact label, else the size variants of a base task (concurrency -> _small/_large)
        selected = [label for label in labels if label == task] or \
                   [label for label in labels if label in (f"{task}_small", f"{task}_large")]
        if not selected:
            raise ToolError(f"task {task!r} not in results; available: {', '.join(labels)}")
        labels = selected

    tasks_out = {}
    lines = [f"core_language results (generated {summary.get('generated', '?')}; "
             f"hyperfine runs={((summary.get('config') or {}).get('runs'))}, "
             f"warmup={((summary.get('config') or {}).get('warmup'))}). Lower is better."]
    for label in labels:
        per = results.get(label) or {}
        rows = []
        for lang, stats in per.items():
            if not isinstance(stats, dict):
                continue
            mean = stats.get("mean")
            rows.append({"language": lang, "mean_s": mean, "stddev_s": stats.get("stddev"),
                         "min_s": stats.get("min"), "max_s": stats.get("max")})
        rows.sort(key=lambda r: (r["mean_s"] is None, r["mean_s"] or 0.0))
        fastest = next((r["mean_s"] for r in rows if isinstance(r["mean_s"], (int, float)) and r["mean_s"] > 0), None)
        for r in rows:
            r["ratio_to_fastest"] = (round(r["mean_s"] / fastest, 3)
                                     if fastest and isinstance(r["mean_s"], (int, float)) else None)
        tasks_out[label] = {"fastest": rows[0]["language"] if rows else None, "languages": rows}
        lines.append(f"\n### {label}")
        if rows:
            lines.append(md_table(
                ["#", "language", "mean (s)", "± stddev", "min", "max", "x fastest"],
                [[i + 1, r["language"], fmt_num(r["mean_s"], 4), fmt_num(r["stddev_s"], 4),
                  fmt_num(r["min_s"], 4), fmt_num(r["max_s"], 4),
                  fmt_num(r["ratio_to_fastest"], 2)] for i, r in enumerate(rows)]))
        else:
            lines.append("(no measurements)")
    return "\n".join(lines), {"available": True, "path": str(path),
                              "generated": summary.get("generated"),
                              "config": summary.get("config"), "tasks": tasks_out}


def _run_overview(run_id: str):
    run = run_path(run_id)
    rj = read_json(run / "run.json") or {}
    scores = read_json(run / "scores.json")
    return {
        "run_id": run_id, "spec": (rj.get("spec") or {}).get("name"), "created_at": rj.get("created_at"),
        "technologies": tech_ids(rj), "builder_model": (rj.get("build") or {}).get("model"),
        "qa_model": (rj.get("qa") or {}).get("model"),
        "build_status": (rj.get("build") or {}).get("status") or {},
        "qa_status": (rj.get("qa") or {}).get("status") or {},
        "has_scores": isinstance(scores, dict),
        "ranking": (scores or {}).get("ranking") if isinstance(scores, dict) else None,
    }


def tool_agentic_list_runs(args):
    ids = list_run_ids()
    runs = [_run_overview(r) for r in reversed(ids)]  # newest first
    if not runs:
        return (f"No agentic_dev runs yet in {rel(runs_dir())}. Start one with "
                "`/bench-run <spec> <tech> <tech>` in Claude Code.",
                {"runs_dir": str(runs_dir()), "runs": []})

    def statuses(d):
        return ", ".join(f"{k}={v}" for k, v in d.items()) or "-"
    rows = []
    for r in runs:
        ranking = ", ".join(f"{e['technology']} {fmt_num(e.get('overall'), 1)}" for e in r["ranking"] or [])
        rows.append([r["run_id"], r["spec"] or "-", r["builder_model"] or "-", r["qa_model"] or "-",
                     statuses(r["build_status"]), statuses(r["qa_status"]), ranking or "not scored"])
    text = md_table(["run", "spec", "builder", "QA", "build", "QA status", "ranking"], rows)
    return text, {"runs_dir": str(runs_dir()), "runs": runs}


def tool_agentic_run_status(args):
    run = run_path(args.get("run_id"))
    ov = _run_overview(run.name)
    techs = []
    for tech in ov["technologies"]:
        b = read_json(within(run / "builds", tech) / "build.json") or {}
        h = read_json(within(run / "qa", tech) / "harness_results" / "summary.json") or {}
        q = read_json(within(run / "qa", tech) / "qa.json") or {}
        totals = b.get("totals") or {}
        acc = h.get("acceptance") or {}
        techs.append({"technology": tech, "build_status": b.get("status"), "delivery_valid": b.get("delivery_valid"),
                      "delivery_problems": b.get("delivery_problems") or [], "tokens": totals.get("total_tokens"),
                      "tool_calls": totals.get("tool_calls"), "wall_clock_s": totals.get("wall_clock_s"),
                      "loc": (b.get("artifacts") or {}).get("loc_total"), "extensions": b.get("extensions") or {},
                      "clean_rebuild": ((h.get("build") or {}).get("exit_code") == 0) if h else None,
                      "acceptance": f"{acc.get('passed')}/{acc.get('total')}" if acc.get("total") else None,
                      "qa_status": ov["qa_status"].get(tech), "scorecard_valid": q.get("scorecard_valid"),
                      "qa_tokens": (q.get("totals") or {}).get("total_tokens")})
    lines = [f"Run {run.name}: spec {ov['spec']}, builder {ov['builder_model']}, QA {ov['qa_model'] or '-'}; "
             f"scores: {'yes' if ov['has_scores'] else 'not yet'}", "",
             md_table(["technology", "build", "delivery ok", "tokens", "tool calls", "minutes", "LOC",
                       "clean rebuild", "acceptance", "QA"],
                      [[t["technology"], t["build_status"] or "-", fmt_num(t["delivery_valid"]), fmt_num(t["tokens"]),
                        fmt_num(t["tool_calls"]), fmt_num((t["wall_clock_s"] or 0) / 60, 1) if t["wall_clock_s"] else "-",
                        fmt_num(t["loc"]), fmt_num(t["clean_rebuild"]), t["acceptance"] or "-", t["qa_status"] or "-"]
                       for t in techs])]
    for t in techs:
        if t["delivery_problems"]:
            lines.append(f"\n{t['technology']} delivery problems: " + "; ".join(t["delivery_problems"]))
        ext = t["extensions"]
        if ext.get("skills") or ext.get("agents"):
            lines.append(f"{t['technology']} added tooling: skills {ext.get('skills') or []}, agents {ext.get('agents') or []}")
    return "\n".join(lines), {**ov, "technologies": techs}


def tool_agentic_scores(args):
    run = run_path(args.get("run_id"))
    scores = read_json(run / "scores.json")
    if not isinstance(scores, dict):
        raise ToolError(f"run {run.name!r} has no scores.json yet. Run `/bench-qa {run.name}` in Claude Code "
                        f"(QA ends with scoring) or `cd agentic_dev && python3 -m agentic_bench finalize {run.name}`.")
    names = scores.get("names") or {}
    cats = list(names)
    techs = scores.get("technologies") or {}
    rows = []
    for i, r in enumerate(scores.get("ranking") or [], 1):
        t = techs.get(r["technology"]) or {}
        rows.append([i, r["technology"], fmt_num(r.get("overall"), 1)]
                    + [fmt_num(((t.get("categories") or {}).get(c) or {}).get("score"), 1) for c in cats])
    weights = scores.get("weights") or {}
    lines = [f"Scores for run {run.name} (0-10, higher is better; weights: "
             + ", ".join(f"{names[c]} {weights.get(c)}" for c in cats) + ")", "",
             md_table(["rank", "technology", "overall"] + [names[c] for c in cats], rows)]
    if scores.get("warnings"):
        lines += ["", "Warnings:"] + [f"- {w}" for w in scores["warnings"]]
    return "\n".join(lines), scores


def tool_agentic_scorecard(args):
    run = run_path(args.get("run_id"))
    tech = check_id(args.get("technology"), "technology")
    qa_dir = within(run / "qa", tech)
    card = read_json(qa_dir / "scorecard.json")
    if not isinstance(card, dict):
        rj = read_json(run / "run.json") or {}
        status = ((rj.get("qa") or {}).get("status") or {}).get(tech)
        raise ToolError(f"no scorecard for {tech!r} in run {run.name!r} (QA status: {status or 'not started'}; "
                        f"technologies: {', '.join(tech_ids(rj)) or '-'}). Run `/bench-qa {run.name} {tech}` in Claude Code.")
    issues = [i for i in (card.get("issues") or []) if isinstance(i, dict)]
    issues.sort(key=lambda i: SEVERITY_ORDER.index(i.get("severity")) if i.get("severity") in SEVERITY_ORDER else 99)
    harness = read_json(qa_dir / "harness_results" / "summary.json") or {}
    acc = harness.get("acceptance") or {}
    scores = card.get("scores") or {}
    lines = [f"QA scorecard: {tech} in run {run.name}", "", str(card.get("summary", "")).strip(), ""]
    if acc.get("total"):
        lines.append(f"Shared harness: {acc.get('passed', 0)}/{acc.get('total', 0)} passed, "
                     f"{acc.get('failed', 0)} failed, {acc.get('errored', 0)} errored")
    lines += ["", md_table(["category", "QA score", "justification"],
                           [[c, fmt_num((s or {}).get("score"), 1), str((s or {}).get("justification", "")).replace("\n", " ")[:240]]
                            for c, s in scores.items() if isinstance(s, dict)]), "", f"Issues ({len(issues)}):"]
    lines += [f"- [{i.get('severity')}] ({i.get('category')}) {i.get('title')} — {i.get('evidence', '')}" for i in issues]
    return "\n".join(lines), {"run_id": run.name, "technology": tech, "scorecard": card, "harness": harness}


def tool_agentic_compare_runs(args):
    ids = args.get("run_ids") or []
    entries = []
    for rid in ids:
        run = run_path(rid)
        rj = read_json(run / "run.json") or {}
        scores = read_json(run / "scores.json") or {}
        e = {"run_id": run.name, "spec": (rj.get("spec") or {}).get("name"),
             "builder_model": (rj.get("build") or {}).get("model"), "qa_model": (rj.get("qa") or {}).get("model"),
             "overall": {}, "tokens": {}}
        for tech in tech_ids(rj):
            b = read_json(within(run / "builds", tech) / "build.json") or {}
            e["tokens"][tech] = (b.get("totals") or {}).get("total_tokens")
            e["overall"][tech] = ((scores.get("technologies") or {}).get(tech) or {}).get("overall")
        entries.append(e)
    techs = sorted({t for e in entries for t in e["overall"]})
    rows = [[e["run_id"], e["spec"] or "-", e["builder_model"] or "-", e["qa_model"] or "-"]
            + [f"{fmt_num(e['overall'].get(t), 1)} ({fmt_num(e['tokens'].get(t))} tok)" if t in e["overall"] else "-"
               for t in techs] for e in entries]
    text = md_table(["run", "spec", "builder", "QA"] + techs, rows)
    if len({e["spec"] for e in entries}) > 1:
        text += "\n\nNote: these runs use different specs; compare rankings, not absolute scores."
    return text, {"runs": entries}


def tool_agentic_rubric(args):
    path = agentic_dir() / "rubric" / "rubric.toml"
    rubric = read_toml(path)
    if not isinstance(rubric, dict):
        raise ToolError(f"cannot read {rel(path)}")
    cats = rubric.get("category") or []
    lines = [f"Rubric v{rubric.get('version', '?')} ({rel(path)}). Five categories, each 0-10; overall = "
             f"weighted mean. Relative metrics: best = 10, -{rubric.get('points_per_doubling')} per doubling. "
             "Anchors: agentic_dev/rubric/RUBRIC.md.", "",
             md_table(["category", "name", "weight", "measured share", "summary"],
                      [[c.get("id"), c.get("name"), c.get("weight"), c.get("measured"), c.get("summary", "")]
                       for c in cats])]
    return "\n".join(lines), rubric


RUN_ID_SCHEMA = {"type": "string", "description": "Run id: a directory name under agentic_dev/runs/ "
                                                  "(see agentic_list_runs), e.g. 20261224-101500-log-analyzer."}
TOOLS = {
    "list_suites": {
        "title": "List benchmark suites",
        "description": "List the benchmark suites in this repo (directories with a README.md and a "
                       "runner, e.g. core_language, agentic_dev) and which results each has "
                       "(result files, summary.json timestamp, number of agentic runs). Start here.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": tool_list_suites,
    },
    "core_language_results": {
        "title": "core_language benchmark results",
        "description": "Cross-language performance results of the core_language suite from "
                       "core_language/results/summary.json: per task, languages sorted by mean wall "
                       "time with stddev/min/max and the ratio to the fastest language. Optionally "
                       "restrict to one task (loop, loop_opt, matmul, matmul_opt, concurrency, "
                       "concurrency_small, concurrency_large, string).",
        "inputSchema": {"type": "object", "properties": {
            "task": {"type": "string", "description": "Task label to show; 'concurrency' selects both "
                                                      "concurrency_small and concurrency_large. Omit for all."}},
            "additionalProperties": False},
        "handler": tool_core_language_results,
    },
    "agentic_list_runs": {
        "title": "List agentic_dev runs",
        "description": "List agentic_dev benchmark runs (agentic_dev/runs/*/run.json), newest first: "
                       "run id, spec, technologies, builder and QA model, build/QA statuses and the "
                       "ranking when scored.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": tool_agentic_list_runs,
    },
    "agentic_run_status": {
        "title": "agentic_dev run status",
        "description": "Detailed status of one agentic_dev run: per technology the build status, "
                       "delivery problems, builder tokens, tool calls, time, lines of code, tooling the "
                       "builder added, clean-rebuild result, shared acceptance counts and QA status.",
        "inputSchema": {"type": "object", "properties": {"run_id": RUN_ID_SCHEMA},
                        "required": ["run_id"], "additionalProperties": False},
        "handler": tool_agentic_run_status,
    },
    "agentic_scores": {
        "title": "agentic_dev scores",
        "description": "Ranking of one agentic_dev run from scores.json: overall score per technology "
                       "and the 0-10 score of the five categories (correctness, robustness, performance, "
                       "design & code quality, agent cost).",
        "inputSchema": {"type": "object", "properties": {"run_id": RUN_ID_SCHEMA},
                        "required": ["run_id"], "additionalProperties": False},
        "handler": tool_agentic_scores,
    },
    "agentic_scorecard": {
        "title": "agentic_dev QA scorecard",
        "description": "The QA evaluator's scorecard for one technology in one run "
                       "(qa/<technology>/scorecard.json): summary, QA scores with justifications, issues "
                       "by severity (critical/major/minor) and shared-harness acceptance counts.",
        "inputSchema": {"type": "object", "properties": {
            "run_id": RUN_ID_SCHEMA,
            "technology": {"type": "string", "description": "Technology id as used in the run, e.g. python, go, rust."}},
            "required": ["run_id", "technology"], "additionalProperties": False},
        "handler": tool_agentic_scorecard,
    },
    "agentic_compare_runs": {
        "title": "Compare agentic_dev runs",
        "description": "Side-by-side overall scores and builder tokens per technology across "
                       "several agentic_dev runs, e.g. the same spec built with different builder or QA "
                       "models, or repeated runs to gauge variance.",
        "inputSchema": {"type": "object", "properties": {
            "run_ids": {"type": "array", "items": RUN_ID_SCHEMA, "minItems": 1, "maxItems": 20,
                        "description": "Run ids to compare (2 or more recommended)."}},
            "required": ["run_ids"], "additionalProperties": False},
        "handler": tool_agentic_compare_runs,
    },
    "agentic_rubric": {
        "title": "agentic_dev scoring rubric",
        "description": "The agentic_dev scoring rubric from agentic_dev/rubric/rubric.toml: the five "
                       "categories with weight, measured share and summary, and the relative-scoring "
                       "parameters.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": tool_agentic_rubric,
    },
}


# ---------------------------------------------------------------------------- argument validation

_JSON_TYPES = {"string": str, "object": dict, "array": list, "boolean": bool}


def _check(value, schema, path):
    t = schema.get("type")
    if t == "integer":
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif t == "number":
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    elif t in _JSON_TYPES:
        ok = isinstance(value, _JSON_TYPES[t])
    else:
        ok = True
    if not ok:
        raise InvalidParams(f"{path} must be of type {t}")
    if "enum" in schema and value not in schema["enum"]:
        raise InvalidParams(f"{path} must be one of {schema['enum']}")
    if t == "array":
        if len(value) < schema.get("minItems", 0):
            raise InvalidParams(f"{path} needs at least {schema['minItems']} item(s)")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise InvalidParams(f"{path} accepts at most {schema['maxItems']} items")
        for i, item in enumerate(value):
            _check(item, schema.get("items") or {}, f"{path}[{i}]")
    if t == "object":
        props = schema.get("properties") or {}
        for req in schema.get("required") or []:
            if req not in value:
                raise InvalidParams(f"missing required argument {req!r}")
        if schema.get("additionalProperties") is False:
            extra = sorted(set(value) - set(props))
            if extra:
                raise InvalidParams(f"unknown argument(s) {extra}; allowed: {sorted(props)}")
        for k, v in value.items():
            if k in props and v is not None:
                _check(v, props[k], k)


# ---------------------------------------------------------------------------- JSON-RPC

def handle_tools_call(params):
    name = params.get("name")
    if not isinstance(name, str) or name not in TOOLS:
        raise InvalidParams(f"unknown tool {name!r}; available: {', '.join(TOOLS)}")
    arguments = params.get("arguments")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise InvalidParams("arguments must be an object")
    tool = TOOLS[name]
    _check(arguments, tool["inputSchema"], "arguments")
    try:
        text, data = tool["handler"](arguments)
        is_error = False
    except InvalidParams:
        raise
    except ToolError as e:
        text, data, is_error = str(e), {"error": str(e)}, True
    except Exception as e:  # unexpected: report as a tool error, keep serving
        log(f"tool {name} crashed:\n{traceback.format_exc()}")
        text, data, is_error = f"internal error in {name}: {e}", {"error": str(e)}, True
    return {"content": [{"type": "text", "text": text}], "structuredContent": data,
            "isError": is_error}


def handle_request(method, params):
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
        return {"protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "title": "Benchmark results",
                               "version": SERVER_VERSION},
                "instructions": "Read-only access to this repo's benchmark results. Start with "
                                "list_suites; core_language_results for the cross-language perf suite; "
                                "agentic_list_runs -> agentic_run_status / agentic_scores / "
                                "agentic_scorecard / agentic_compare_runs for agentic_dev runs; "
                                "agentic_rubric explains the scoring categories."}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [{"name": n, "title": t["title"], "description": t["description"],
                           "inputSchema": t["inputSchema"],
                           "annotations": {"title": t["title"], "readOnlyHint": True,
                                           "destructiveHint": False, "idempotentHint": True,
                                           "openWorldHint": False}}
                          for n, t in TOOLS.items()]}
    if method == "tools/call":
        return handle_tools_call(params)
    return None  # -> method not found


def error(id_, code, message):
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def process(msg):
    """Handle one decoded JSON-RPC message; return a response dict or None."""
    if not isinstance(msg, dict):
        return error(None, -32600, "invalid request: expected a JSON object")
    has_id = "id" in msg
    id_ = msg.get("id")
    method = msg.get("method")
    if method is None:
        return None  # a response from the client (we never send requests) -> ignore
    if not isinstance(method, str) or msg.get("jsonrpc") != "2.0":
        return error(id_, -32600, "invalid request: need jsonrpc '2.0' and a string method") if has_id else None
    params = msg.get("params")
    if params is None:
        params = {}
    if not has_id:  # notification: never answered (notifications/initialized, cancelled, ...)
        return None
    if not isinstance(params, dict):
        return error(id_, -32602, "params must be an object")
    try:
        result = handle_request(method, params)
    except InvalidParams as e:
        return error(id_, -32602, str(e))
    except Exception as e:
        log(f"{method} failed:\n{traceback.format_exc()}")
        return error(id_, -32603, f"internal error: {e}")
    if result is None:
        return error(id_, -32601, f"method not found: {method}")
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def send(obj):
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str) + "\n"
    sys.stdout.buffer.write(data.encode("utf-8"))
    sys.stdout.buffer.flush()


def main():
    log(f"v{SERVER_VERSION} starting; repo root {repo_root()}")
    stdin = sys.stdin.buffer
    while True:
        line = stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            send(error(None, -32700, f"parse error: {e}"))
            continue
        if isinstance(msg, list):  # JSON-RPC batch (older protocol revisions)
            replies = [r for r in (process(m) for m in msg) if r is not None] if msg else \
                [error(None, -32600, "invalid request: empty batch")]
            if replies:
                send(replies)
            continue
        reply = process(msg)
        if reply is not None:
            send(reply)
    log("stdin closed; exiting")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
