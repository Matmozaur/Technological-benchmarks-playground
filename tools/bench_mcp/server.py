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


def load_scores(run: Path):
    """(scores dict, source filename) — final scores.json, else the preliminary one."""
    for name in ("scores.json", "scores.preliminary.json"):
        data = read_json(run / name)
        if isinstance(data, dict):
            return data, name
    return None, None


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
    run = runs_dir() / run_id
    rj = read_json(run / "run.json") or {}
    scores, scores_src = load_scores(run)
    build = rj.get("build") or {}
    qa = rj.get("qa") or {}
    return {
        "run_id": run_id,
        "created_at": rj.get("created_at"),
        "spec": (rj.get("spec") or {}).get("name"),
        "technologies": tech_ids(rj),
        "builder_model": build.get("model"),
        "qa_model": qa.get("model"),
        "sandbox": build.get("sandbox"),
        "build_status": build.get("status") or {},
        "qa_status": qa.get("status") or {},
        "has_scores": scores_src == "scores.json",
        "has_preliminary_scores": (run / "scores.preliminary.json").is_file(),
        "calibrated": (scores or {}).get("calibrated") if scores else None,
        "ranking": (scores or {}).get("ranking") if scores_src == "scores.json" else None,
        "has_report": (run / "report" / "report.md").is_file(),
        "valid_run_json": bool(rj),
    }


def tool_agentic_list_runs(args):
    ids = list_run_ids()
    runs = [_run_overview(r) for r in reversed(ids)]  # newest first
    if not runs:
        return (f"No agentic_dev runs yet in {rel(runs_dir())}. Start one with "
                "`cd agentic_dev && python3 -m agentic_bench run --spec specs/<name> --tech <a> <b>`.",
                {"runs_dir": str(runs_dir()), "runs": []})

    def statuses(d):
        return ", ".join(f"{k}={v}" for k, v in d.items()) or "-"

    rows = [[r["run_id"], r["spec"] or "-", " ".join(r["technologies"]) or "-",
             r["builder_model"] or "-", r["qa_model"] or "-", statuses(r["build_status"]),
             statuses(r["qa_status"]),
             ("yes" + (" (calibrated)" if r["calibrated"] else "")) if r["has_scores"]
             else ("preliminary" if r["has_preliminary_scores"] else "no"),
             " > ".join(r["ranking"] or []) or "-"] for r in runs]
    text = (f"{len(runs)} run(s) in {rel(runs_dir())} (newest first):\n\n"
            + md_table(["run_id", "spec", "technologies", "builder", "qa", "build status",
                        "qa status", "scores", "ranking"], rows))
    return text, {"runs_dir": str(runs_dir()), "runs": runs}


def tool_agentic_run_status(args):
    run = run_path(args.get("run_id"))
    run_id = run.name
    rj = read_json(run / "run.json") or {}
    overview = _run_overview(run_id)
    techs = tech_ids(rj)
    builds_dir = run / "builds"
    if builds_dir.is_dir():  # include builds present on disk but missing from run.json
        for p in sorted(builds_dir.iterdir()):
            if p.is_dir() and p.name not in techs and ID_RE.match(p.name):
                techs.append(p.name)

    per_tech = {}
    totals_all = {"total_cost_usd": 0.0, "num_turns": 0, "wall_clock_s": 0.0}
    for tech in techs:
        b = read_json(builds_dir / tech / "build.json")
        entry = {"build_status": (overview["build_status"] or {}).get(tech),
                 "build_json": isinstance(b, dict)}
        if isinstance(b, dict):
            t = b.get("totals") or {}
            entry.update({
                "build_status": b.get("status", entry["build_status"]),
                "delivery_valid": b.get("delivery_valid"),
                "delivery_problems": b.get("delivery_problems") or [],
                "model": b.get("model"),
                "started_at": b.get("started_at"), "finished_at": b.get("finished_at"),
                "totals": t,
                "phases": [{"name": ph.get("name"), "subtype": ph.get("subtype"),
                            "num_turns": ph.get("num_turns"), "total_cost_usd": ph.get("total_cost_usd"),
                            "wall_clock_s": ph.get("wall_clock_s"), "is_error": ph.get("is_error")}
                           for ph in (b.get("phases") or []) if isinstance(ph, dict)],
                "artifacts": b.get("artifacts"),
                "extensions": b.get("extensions"),
            })
            for k in totals_all:
                v = t.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    totals_all[k] += v
        qa_dir = run / "qa" / tech
        session = read_json(qa_dir / "session.json")
        harness = read_json(qa_dir / "harness_results" / "summary.json")
        entry["qa"] = {
            "status": (overview["qa_status"] or {}).get(tech),
            "scorecard": (qa_dir / "scorecard.json").is_file(),
            "qa_report": (qa_dir / "QA_REPORT.md").is_file(),
            "acceptance": (harness or {}).get("acceptance") if isinstance(harness, dict) else None,
            "session_cost_usd": (session or {}).get("total_cost_usd") if isinstance(session, dict) else None,
            "session_turns": (session or {}).get("num_turns") if isinstance(session, dict) else None,
        }
        per_tech[tech] = entry

    qa_sessions = {}
    for name in ("plan", "calibration"):
        s = read_json(run / "qa" / name / "session.json")
        if isinstance(s, dict):
            qa_sessions[name] = {"total_cost_usd": s.get("total_cost_usd"),
                                 "num_turns": s.get("num_turns"), "subtype": s.get("subtype")}

    lines = [f"Run {run_id}: spec {overview['spec'] or '?'}, created {overview['created_at'] or '?'}",
             f"Builder model {overview['builder_model'] or '?'} ({overview['sandbox'] or '?'} sandbox); "
             f"QA model {overview['qa_model'] or 'not started'}",
             f"QA phases: " + (", ".join(f"{k}={v}" for k, v in overview["qa_status"].items()) or "not started"),
             f"Scores: " + ("final" + (" (calibrated)" if overview["calibrated"] else "")
                            if overview["has_scores"] else
                            "preliminary only" if overview["has_preliminary_scores"] else "none yet"),
             ""]
    rows = []
    for tech, e in per_tech.items():
        t = e.get("totals") or {}
        acc = (e["qa"].get("acceptance") or {})
        acc_txt = (f"{acc.get('passed', 0)}/{acc.get('total', 0)}" if acc.get("ran", True) and acc
                   else "-")
        rows.append([tech, e.get("build_status") or "-",
                     {True: "yes", False: "NO"}.get(e.get("delivery_valid"), "-"),
                     fmt_num(t.get("total_cost_usd")), fmt_num(t.get("num_turns")),
                     fmt_num(t.get("wall_clock_s"), 0), fmt_num(t.get("tool_errors")),
                     e["qa"].get("status") or "-", "yes" if e["qa"]["scorecard"] else "no", acc_txt])
    lines.append(md_table(["tech", "build", "delivery ok", "build $", "turns", "wall s",
                           "tool errors", "qa", "scorecard", "acceptance"], rows)
                 if rows else "(no technologies recorded)")
    lines.append(f"\nBuild totals: ${totals_all['total_cost_usd']:.2f}, "
                 f"{totals_all['num_turns']} turns, {totals_all['wall_clock_s']:.0f}s wall clock (summed).")
    for tech, e in per_tech.items():
        if e.get("delivery_problems"):
            lines.append(f"- {tech} delivery problems: " + "; ".join(map(str, e["delivery_problems"])))
    data = {"run": overview, "technologies": per_tech, "build_totals": totals_all,
            "qa_sessions": qa_sessions, "run_json": rj}
    return "\n".join(lines), data


def tool_agentic_scores(args):
    run = run_path(args.get("run_id"))
    scores, src = load_scores(run)
    if scores is None:
        raise ToolError(f"run {run.name!r} has no scores.json yet. Run "
                        f"`python3 -m agentic_bench qa {run.name}` (QA ends with scoring) or "
                        f"`python3 -m agentic_bench score {run.name}`.")
    profiles = scores.get("profiles") or {}
    profile = args.get("profile") or scores.get("default_profile") or (next(iter(profiles), None))
    if profiles and profile not in profiles:
        raise ToolError(f"unknown profile {profile!r}; available: {', '.join(profiles)}")
    categories = [c for c in (scores.get("categories") or []) if isinstance(c, dict) and c.get("id")]
    cat_ids = [c["id"] for c in categories]
    techs = scores.get("technologies") or {}
    if not cat_ids:  # derive from technologies when the category list is absent
        for t in techs.values():
            for cid in ((t or {}).get("categories") or {}):
                if cid not in cat_ids:
                    cat_ids.append(cid)
    names = {c["id"]: c.get("name", c["id"]) for c in categories}

    board = []
    for tech, t in techs.items():
        t = t or {}
        board.append({"technology": tech, "overall": (t.get("overall") or {}).get(profile),
                      "all_profiles": t.get("overall") or {}, "rank_default": t.get("rank")})
    board.sort(key=lambda r: (r["overall"] is None, -(r["overall"] or 0.0)))
    for i, r in enumerate(board):
        r["rank"] = i + 1
    matrix = {}
    for tech, t in techs.items():
        cats = (t or {}).get("categories") or {}
        matrix[tech] = {cid: (cats.get(cid) or {}).get("score") if isinstance(cats.get(cid), dict)
                        else cats.get(cid) for cid in cat_ids}

    order = [r["technology"] for r in board]
    weights = profiles.get(profile) or {}
    lines = [f"Scores for run {run.name} ({src}{', calibrated' if scores.get('calibrated') else ''}); "
             f"profile '{profile}' (default '{scores.get('default_profile')}'). Scale 0-10, higher is better.",
             "", md_table(["rank", "technology", f"overall ({profile})"] +
                          [p for p in profiles if p != profile],
                          [[r["rank"], r["technology"], fmt_num(r["overall"])] +
                           [fmt_num(r["all_profiles"].get(p)) for p in profiles if p != profile]
                           for r in board]),
             "", "Category matrix (weight in this profile in brackets):", "",
             md_table(["category"] + order,
                      [[f"{names.get(cid, cid)} [{weights.get(cid, 0)}]"] +
                       [fmt_num(matrix[t].get(cid), 1) for t in order] for cid in cat_ids])]
    if scores.get("warnings"):
        lines += ["", "Warnings:"] + [f"- {w}" for w in scores["warnings"]]
    data = {"run_id": run.name, "source": src, "calibrated": scores.get("calibrated"),
            "profile": profile, "default_profile": scores.get("default_profile"),
            "profile_weights": weights, "leaderboard": board,
            "categories": categories or [{"id": c} for c in cat_ids], "matrix": matrix,
            "ranking": scores.get("ranking"), "warnings": scores.get("warnings") or []}
    return "\n".join(lines), data


def tool_agentic_scorecard(args):
    run = run_path(args.get("run_id"))
    tech = check_id(args.get("technology"), "technology")
    qa_dir = within(run / "qa", tech)
    card = read_json(qa_dir / "scorecard.json")
    if not isinstance(card, dict):
        rj = read_json(run / "run.json") or {}
        status = ((rj.get("qa") or {}).get("status") or {}).get(tech)
        known = [t for t in tech_ids(rj)]
        raise ToolError(f"no scorecard for {tech!r} in run {run.name!r} "
                        f"(QA status: {status or 'not started'}; technologies: {', '.join(known) or '-'}). "
                        f"Run `python3 -m agentic_bench qa {run.name} --tech {tech}`.")

    issues = [i for i in (card.get("issues") or []) if isinstance(i, dict)]
    by_sev = {s: [] for s in SEVERITY_ORDER}
    for i in issues:
        by_sev.setdefault(str(i.get("severity", "info")), []).append(
            {k: i.get(k) for k in ("category", "title", "details", "evidence")})
    reqs = [r for r in (card.get("requirements") or []) if isinstance(r, dict)]
    req_counts = {}
    for r in reqs:
        req_counts[r.get("status")] = req_counts.get(r.get("status"), 0) + 1
    tests = [t for t in (card.get("tests_performed") or []) if isinstance(t, dict)]
    test_counts = {}
    for t in tests:
        key = f"{t.get('kind')}:{t.get('result')}"
        test_counts[key] = test_counts.get(key, 0) + 1
    scores = card.get("scores") or {}
    harness = read_json(qa_dir / "harness_results" / "summary.json")
    acceptance = harness.get("acceptance") if isinstance(harness, dict) else None
    final_scores, _ = load_scores(run)
    final = (((final_scores or {}).get("technologies") or {}).get(tech) or {}) if final_scores else {}

    lines = [f"QA scorecard: {tech} in run {run.name}", "", str(card.get("summary", "")).strip(), ""]
    if final.get("overall"):
        lines.append("Overall (scores.json): " + ", ".join(
            f"{p} {fmt_num(v)}" for p, v in final["overall"].items()) +
            (f"; rank {final.get('rank')}" if final.get("rank") else ""))
    if acceptance:
        lines.append(f"Shared harness: {acceptance.get('passed', 0)}/{acceptance.get('total', 0)} passed, "
                     f"{acceptance.get('failed', 0)} failed, {acceptance.get('errored', 0)} errored")
    lines.append("Requirements: " + (", ".join(f"{k}={v}" for k, v in req_counts.items()) or "-"))
    not_ok = [r for r in reqs if r.get("status") not in ("pass", "untestable")]
    for r in not_ok:
        lines.append(f"  - {r.get('id')}: {r.get('status')} — {r.get('evidence', '')}")
    lines += ["", "QA scores:"]
    lines.append(md_table(["category", "score", "confidence", "justification"],
                          [[cid, fmt_num((s or {}).get("score"), 1), (s or {}).get("confidence", "-"),
                            str((s or {}).get("justification", "")).replace("\n", " ")[:200]]
                           for cid, s in scores.items() if isinstance(s, dict)]))
    lines += ["", "Strengths:"] + [f"- {s}" for s in card.get("strengths") or []]
    lines += ["", "Weaknesses:"] + [f"- {s}" for s in card.get("weaknesses") or []]
    lines += ["", f"Issues ({len(issues)}):"]
    for sev in list(by_sev):
        for i in by_sev[sev]:
            lines.append(f"- [{sev}] ({i.get('category')}) {i.get('title')}"
                         + (f" — evidence: {i['evidence']}" if i.get("evidence") else ""))
    probe = card.get("extensibility_probe") or {}
    if probe:
        lines += ["", f"Extensibility probe: attempted={probe.get('attempted')}, "
                      f"succeeded={probe.get('succeeded')}, difficulty={probe.get('difficulty')} — "
                      f"{probe.get('summary', '')}"]
    if card.get("harness_disputes"):
        lines += ["", "Harness disputes:"] + [f"- {d.get('test_id')}: {d.get('reason')}"
                                             for d in card["harness_disputes"] if isinstance(d, dict)]
    data = {"run_id": run.name, "technology": tech, "summary": card.get("summary"),
            "strengths": card.get("strengths") or [], "weaknesses": card.get("weaknesses") or [],
            "issues_by_severity": by_sev,
            "issue_counts": {k: len(v) for k, v in by_sev.items()},
            "scores": scores, "requirements_summary": req_counts,
            "requirements_not_passing": not_ok, "tests_performed_summary": test_counts,
            "extensibility_probe": probe, "harness_disputes": card.get("harness_disputes") or [],
            "harness_acceptance": acceptance, "final": final or None,
            "qa_report": rel(qa_dir / "QA_REPORT.md") if (qa_dir / "QA_REPORT.md").is_file() else None}
    return "\n".join(lines), data


def tool_agentic_compare_runs(args):
    run_ids = args.get("run_ids")
    profile_arg = args.get("profile")
    runs = []
    for rid in run_ids:
        run = run_path(rid)
        rj = read_json(run / "run.json") or {}
        scores, src = load_scores(run)
        profile = profile_arg or (scores or {}).get("default_profile")
        entry = {"run_id": run.name, "spec": (rj.get("spec") or {}).get("name"),
                 "builder_model": (rj.get("build") or {}).get("model"),
                 "qa_model": (rj.get("qa") or {}).get("model"),
                 "scores_source": src, "profile": profile, "overall": {}, "build_cost_usd": {},
                 "rank": {}}
        for tech in tech_ids(rj):
            b = read_json(run / "builds" / tech / "build.json") if ID_RE.match(tech) else None
            if isinstance(b, dict):
                entry["build_cost_usd"][tech] = (b.get("totals") or {}).get("total_cost_usd")
        if scores:
            techs = scores.get("technologies") or {}
            for tech, t in techs.items():
                entry["overall"][tech] = ((t or {}).get("overall") or {}).get(profile)
            ordered = sorted((t for t in entry["overall"] if entry["overall"][t] is not None),
                             key=lambda t: -entry["overall"][t])
            entry["rank"] = {t: i + 1 for i, t in enumerate(ordered)}
        runs.append(entry)

    all_techs = []
    for e in runs:
        for t in list(e["overall"]) + list(e["build_cost_usd"]):
            if t not in all_techs:
                all_techs.append(t)
    specs = {e["spec"] for e in runs}
    headers = ["technology"] + [f"{e['run_id']} ({e['builder_model'] or '?'}/{e['qa_model'] or '?'})"
                                for e in runs]
    lines = [f"Overall scores per technology across {len(runs)} run(s)"
             + (f", profile '{profile_arg}'" if profile_arg else " (each run's default profile)")
             + ". Columns: run (builder/QA model).", ""]
    if len(specs) > 1:
        lines.append(f"Note: runs use different specs ({', '.join(str(s) for s in specs)}); "
                     "scores are relative within a run and not directly comparable across specs.\n")
    lines.append(md_table(headers, [[t] + [
        (f"{fmt_num(e['overall'].get(t))} (#{e['rank'][t]})" if t in e["rank"]
         else fmt_num(e["overall"].get(t))) for e in runs] for t in all_techs]))
    lines += ["", "Builder cost (USD):", "",
              md_table(headers, [[t] + [fmt_num(e["build_cost_usd"].get(t)) for e in runs]
                                 for t in all_techs])]
    unscored = [e["run_id"] for e in runs if not e["scores_source"]]
    if unscored:
        lines.append(f"\nNot scored yet: {', '.join(unscored)}")
    for e in runs:
        if e["scores_source"] == "scores.preliminary.json":
            lines.append(f"\n{e['run_id']}: using preliminary (uncalibrated) scores")
    matrix = {t: {e["run_id"]: e["overall"].get(t) for e in runs} for t in all_techs}
    return "\n".join(lines), {"runs": runs, "technologies": all_techs, "overall_matrix": matrix}


def tool_agentic_rubric(args):
    path = agentic_dir() / "rubric" / "rubric.toml"
    if tomllib is None:
        raise ToolError("reading rubric.toml needs Python >= 3.11 (tomllib)")
    rubric = read_toml(path)
    if not isinstance(rubric, dict):
        raise ToolError(f"{rel(path)} is missing or invalid TOML")
    categories = [c for c in rubric.get("category") or [] if isinstance(c, dict)]
    profiles = rubric.get("profiles") or {}
    pnames = list(profiles)
    lines = [f"Rubric v{rubric.get('version', '?')} ({rel(path)}); default profile "
             f"'{rubric.get('default_profile')}'. Every category is scored 0-10; overall = "
             "weighted mean per profile. Anchors: agentic_dev/rubric/RUBRIC.md.", ""]
    lines.append(md_table(
        ["category", "source", "summary"] + pnames,
        [[f"{c.get('name', c.get('id'))} (`{c.get('id')}`)",
          c.get("source", "?") + (f" {c['objective_weight']}" if c.get("objective_weight") is not None else ""),
          c.get("summary", "")] + [str((profiles.get(p) or {}).get(c.get("id"), 0)) for p in pnames]
         for c in categories]))
    lines += ["", "Sources: qa = QA scorecard only; objective = computed from metrics; "
                  "blend w = w*objective + (1-w)*qa."]
    obj = rubric.get("objective") or {}
    if obj:
        lines.append("Objective parameters: " + ", ".join(f"{k}={v}" for k, v in obj.items()))
    return "\n".join(lines), {"path": str(path), "version": rubric.get("version"),
                              "default_profile": rubric.get("default_profile"),
                              "objective": obj, "categories": categories, "profiles": profiles}


RUN_ID_SCHEMA = {"type": "string", "description": "Run id: a directory name under agentic_dev/runs/ "
                                                  "(see agentic_list_runs), e.g. 20261224-101500-log-analyzer."}
PROFILE_SCHEMA = {"type": "string", "description": "Weight profile from rubric.toml, e.g. agentic_fit "
                                                   "(default), production_quality, cost_sensitive, "
                                                   "performance_critical."}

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
                       "run id, spec, technologies, builder and QA model, build/QA statuses, whether "
                       "final (or preliminary) scores exist and the ranking.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": tool_agentic_list_runs,
    },
    "agentic_run_status": {
        "title": "agentic_dev run status",
        "description": "Detailed status of one agentic_dev run: run.json metadata, per-technology "
                       "build status, delivery validity/problems and build.json totals (USD cost, "
                       "turns, wall clock, tool errors, tokens), artifacts and self-added extensions, "
                       "QA status per technology (scorecard present, shared-harness acceptance counts, "
                       "QA session cost).",
        "inputSchema": {"type": "object", "properties": {"run_id": RUN_ID_SCHEMA},
                        "required": ["run_id"], "additionalProperties": False},
        "handler": tool_agentic_run_status,
    },
    "agentic_scores": {
        "title": "agentic_dev scores",
        "description": "Leaderboard and category matrix of one agentic_dev run from scores.json "
                       "(falls back to scores.preliminary.json): overall score per technology for the "
                       "chosen weight profile (plus the other profiles) and the 0-10 score of every "
                       "category (requirements completeness, correctness, robustness, performance, "
                       "token cost, agent efficiency, ...).",
        "inputSchema": {"type": "object", "properties": {"run_id": RUN_ID_SCHEMA,
                                                         "profile": PROFILE_SCHEMA},
                        "required": ["run_id"], "additionalProperties": False},
        "handler": tool_agentic_scores,
    },
    "agentic_scorecard": {
        "title": "agentic_dev QA scorecard",
        "description": "The QA agent's scorecard for one technology in one run "
                       "(qa/<technology>/scorecard.json): verdict summary, strengths, weaknesses, "
                       "issues grouped by severity (critical/major/minor/info), per-category QA "
                       "scores with confidence and justification, requirement status counts and "
                       "non-passing requirements, extensibility-probe outcome, harness disputes and "
                       "shared-harness acceptance counts.",
        "inputSchema": {"type": "object", "properties": {
            "run_id": RUN_ID_SCHEMA,
            "technology": {"type": "string", "description": "Technology id as used in the run, e.g. python, go, rust."}},
            "required": ["run_id", "technology"], "additionalProperties": False},
        "handler": tool_agentic_scorecard,
    },
    "agentic_compare_runs": {
        "title": "Compare agentic_dev runs",
        "description": "Side-by-side overall scores (and builder USD cost) per technology across "
                       "several agentic_dev runs — e.g. the same spec built with different builder or "
                       "QA models, or repeated runs to gauge variance. Uses each run's default "
                       "profile unless one is given.",
        "inputSchema": {"type": "object", "properties": {
            "run_ids": {"type": "array", "items": RUN_ID_SCHEMA, "minItems": 1, "maxItems": 20,
                        "description": "Run ids to compare (2 or more recommended)."},
            "profile": PROFILE_SCHEMA},
            "required": ["run_ids"], "additionalProperties": False},
        "handler": tool_agentic_compare_runs,
    },
    "agentic_rubric": {
        "title": "agentic_dev scoring rubric",
        "description": "The agentic_dev scoring rubric from agentic_dev/rubric/rubric.toml: every "
                       "category (id, name, source qa/objective/blend, summary), the weight of each "
                       "category in every profile, and the objective-scoring parameters.",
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
