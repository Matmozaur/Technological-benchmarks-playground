"""Report generation: report/report.md, report/report.json and optional PNG charts
(docs/ARCHITECTURE.md §1, §4). Charts need matplotlib; without it they are skipped.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from . import scoring as _scoring
from . import util
from .layout import RunLayout

SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2, "info": 3}
MAX_ISSUES = 6

# Reference palette (validated categorical slot 1 + one-hue sequential ramp).
SERIES_COLOR = "#257de0"
SEQUENTIAL = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
NA_COLOR = "#efefef"
TEXT = "#191919"
TEXT_SECONDARY = "#666666"


# ------------------------------------------------------------------ formatting
def _f(v: Any, nd: int = 1, na: str = "n/a") -> str:
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
        return na
    return f"{v:.{nd}f}"


def _int(v: Any) -> str:
    if isinstance(v, dict):          # e.g. tool_calls by tool name
        v = sum(x for x in v.values() if isinstance(x, (int, float)))
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return "n/a"
    return f"{int(v):,}"


def _usd(v: Any) -> str:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return "n/a"
    return f"${v:,.2f}"


def _duration(v: Any) -> str:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        return "n/a"
    s = int(round(v))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {sec:02d}s"
    return f"{sec}s"


def _metric(v: Any) -> str:
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
        return "—"
    if abs(v) >= 1e4:
        return f"{v:,.0f}"
    return f"{v:.4g}"


def _cell(text: Any) -> str:
    """Make a value safe for a one-line Markdown table cell."""
    s = "" if text is None else str(text)
    return s.replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def _table(header: list[str], rows: list[list[Any]], align: list[str] | None = None) -> str:
    align = align or ["l"] + ["r"] * (len(header) - 1)
    sep = {"l": "---", "r": "---:", "c": ":---:"}
    out = ["| " + " | ".join(_cell(h) for h in header) + " |",
           "| " + " | ".join(sep.get(a, "---") for a in align) + " |"]
    out += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return "\n".join(out)


def _step_status(step: dict | None) -> str:
    step = step or {}
    if not step.get("ran"):
        return "not run" + (f" ({step['reason']})" if step.get("reason") else "")
    if step.get("timed_out"):
        return f"timeout ({_duration(step.get('duration_s'))})"
    if step.get("exit_code") == 0:
        return f"ok ({_duration(step.get('duration_s'))})"
    return f"FAILED (exit {step.get('exit_code')})"


def _rel(path: Path, base: Path) -> str:
    return Path(os.path.relpath(path, base)).as_posix()


# ----------------------------------------------------------------------- data
def _collect(layout: RunLayout, techs: list[str]) -> dict[str, dict]:
    data = {}
    for tech in techs:
        inp = _scoring.load_tech_inputs(layout, tech)
        inp["probe_diff"] = util.read_json(layout.qa_tech_out(tech) / "probe_diff.json")
        inp["qa_report_exists"] = layout.qa_report(tech).is_file()
        data[tech] = inp
    return data


def _extensions(build: dict) -> list[str]:
    ext = build.get("extensions") or {}
    out = []
    for key, prefix in (("skills_added", "skill"), ("agents_added", "agent"),
                        ("mcp_servers", "mcp"), ("plugins_enabled", "plugin")):
        for name in ext.get(key) or []:
            out.append(f"{prefix}:{name}")
    return out


def _key_metrics(inp: dict) -> dict:
    build = inp["build"]
    tot = build.get("totals") or {}
    summary = inp["summary"] or {}
    perf = inp["perf"] if isinstance(inp["perf"], dict) else {}
    return {
        "build_status": build.get("status"),
        "delivery_valid": build.get("delivery_valid"),
        "totals": tot,
        "artifacts": build.get("artifacts") or {},
        "extensions": _extensions(build),
        "harness": {k: summary.get(k) for k in ("setup", "build", "builder_tests", "acceptance", "perf")
                    if k in summary},
        "perf_metrics": [m for m in perf.get("metrics") or [] if isinstance(m, dict)],
        "probe_diff": inp.get("probe_diff"),
    }


# --------------------------------------------------------------------- charts
def _charts(scores: dict, data: dict[str, dict], out_dir: Path) -> tuple[list[str], str]:
    """Write overall.png, heatmap.png, cost.png. Returns (files, note)."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.colors import LinearSegmentedColormap
    except Exception:  # noqa: BLE001 - any import problem means "no charts"
        return [], "charts skipped: matplotlib is not installed (pip install matplotlib)"
    techs = scores.get("ranking") or list(scores.get("technologies", {}))
    if not techs:
        return [], "charts skipped: no technologies"
    dp = scores["default_profile"]
    tdata = scores["technologies"]
    files: list[str] = []
    plt.rcParams.update({"font.size": 10, "axes.edgecolor": "#cccccc", "axes.labelcolor": TEXT,
                         "xtick.color": TEXT_SECONDARY, "ytick.color": TEXT_SECONDARY,
                         "axes.titleweight": "bold"})

    def _style(ax):
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.grid(axis="x", color="#e6e6e6", linewidth=0.8)
        ax.set_axisbelow(True)

    try:
        # overall.png — horizontal bars, best on top, direct value labels.
        vals = [tdata[t]["overall"].get(dp) for t in techs]
        fig, ax = plt.subplots(figsize=(7, 0.55 * len(techs) + 1.4), dpi=150)
        ys = list(range(len(techs)))[::-1]
        ax.barh(ys, [v or 0 for v in vals], color=SERIES_COLOR, height=0.6)
        for y, v in zip(ys, vals):
            ax.text((v or 0) + 0.12, y, _f(v, 2), va="center", color=TEXT, fontsize=9)
        ax.set_yticks(ys, techs)
        ax.set_xlim(0, 10.8)
        ax.set_xlabel(f"overall score ({dp}, 0–10)")
        ax.set_title("Overall score")
        _style(ax)
        fig.tight_layout()
        fig.savefig(out_dir / "overall.png")
        plt.close(fig)
        files.append("overall.png")

        # heatmap.png — technologies × categories, one-hue sequential ramp.
        cats = scores["categories"]
        grid = [[tdata[t]["categories"].get(c["id"], {}).get("score") for c in cats] for t in techs]
        cmap = LinearSegmentedColormap.from_list("abench", SEQUENTIAL)
        cmap.set_bad(NA_COLOR)
        import numpy as np  # matplotlib depends on numpy
        arr = np.array([[np.nan if v is None else v for v in row] for row in grid], dtype=float)
        fig, ax = plt.subplots(figsize=(max(7, 0.75 * len(cats) + 2), 0.55 * len(techs) + 2.6), dpi=150)
        im = ax.imshow(np.ma.masked_invalid(arr), cmap=cmap, vmin=0, vmax=10, aspect="auto")
        ax.set_xticks(range(len(cats)), [c["id"] for c in cats], rotation=40, ha="right")
        ax.set_yticks(range(len(techs)), techs)
        for i, row in enumerate(grid):
            for j, v in enumerate(row):
                dark = v is not None and v >= 6
                ax.text(j, i, _f(v), ha="center", va="center", fontsize=8,
                        color="white" if dark else TEXT)
        ax.set_xticks([x - 0.5 for x in range(1, len(cats))], minor=True)
        ax.set_yticks([y - 0.5 for y in range(1, len(techs))], minor=True)
        ax.grid(which="minor", color="white", linewidth=2)
        ax.tick_params(which="minor", length=0)
        for spine in ax.spines.values():
            spine.set_visible(False)
        fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02, label="score (0–10)")
        ax.set_title("Category scores")
        fig.tight_layout()
        fig.savefig(out_dir / "heatmap.png")
        plt.close(fig)
        files.append("heatmap.png")

        # cost.png — builder cost (or weighted tokens) vs overall score.
        xs, ys2, labels, basis = [], [], [], "total_cost_usd"
        costs = {t: (data[t]["build"].get("totals") or {}).get("total_cost_usd") for t in techs}
        if not all(isinstance(c, (int, float)) and c > 0 for c in costs.values()):
            basis = "weighted_tokens"
        for t in techs:
            ov = tdata[t]["overall"].get(dp)
            if basis == "total_cost_usd":
                x = costs[t]
            else:
                x = tdata[t]["categories"].get("token_cost", {}).get("details", {}).get("weighted_tokens")
            if isinstance(x, (int, float)) and x > 0 and ov is not None:
                xs.append(x)
                ys2.append(ov)
                labels.append(t)
        if xs:
            fig, ax = plt.subplots(figsize=(7, 4.5), dpi=150)
            ax.scatter(xs, ys2, s=64, color=SERIES_COLOR, edgecolors="white", linewidths=2, zorder=3)
            for x, y, lab in zip(xs, ys2, labels):
                ax.annotate(lab, (x, y), textcoords="offset points", xytext=(7, 5), fontsize=9, color=TEXT)
            ax.set_xlabel("builder cost (USD)" if basis == "total_cost_usd" else "builder weighted tokens")
            ax.set_ylabel(f"overall score ({dp})")
            ax.set_ylim(0, 10.5)
            ax.set_xlim(0, max(xs) * 1.2)
            ax.set_title("Cost vs. overall score (up and to the left is better)")
            _style(ax)
            ax.grid(axis="y", color="#e6e6e6", linewidth=0.8)
            fig.tight_layout()
            fig.savefig(out_dir / "cost.png")
            plt.close(fig)
            files.append("cost.png")
    except Exception as exc:  # noqa: BLE001 - charts are best-effort
        plt.close("all")
        return files, f"some charts could not be drawn: {exc!r}"
    return files, ""


# --------------------------------------------------------------------- report
def _load_scores(cfg: dict, layout: RunLayout) -> dict:
    scores = util.read_json(layout.scores_json)
    if not isinstance(scores, dict) or "technologies" not in scores:
        scores = _scoring.score_run(cfg, layout, calibrated=True)
    return scores


def write_report(cfg: dict, layout: RunLayout) -> Path:
    """Write report/report.md, report/report.json and charts; return report.md."""
    out_dir = layout.report_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    scores = _load_scores(cfg, layout)
    run = util.read_json(layout.run_json, {}) or {}
    calibration_raw = util.read_json(layout.calibration_json())
    techs = list(scores.get("ranking") or scores.get("technologies", {}).keys())
    data = _collect(layout, techs)
    chart_files, chart_note = _charts(scores, data, out_dir)
    md = _render_markdown(layout, run, scores, data, calibration_raw, chart_files, chart_note)
    report_md = out_dir / "report.md"
    report_md.write_text(md, encoding="utf-8")
    util.write_json(out_dir / "report.json", {
        "schema_version": "1.0",
        "run_id": layout.run_id,
        "generated_at": util.now_iso(),
        "run": {
            "spec": (run.get("spec") or {}).get("name"),
            "technologies": run.get("technologies", []),
            "builder_model": (run.get("build") or {}).get("model"),
            "qa_model": (run.get("qa") or {}).get("model"),
            "sandbox": {"build": (run.get("build") or {}).get("sandbox"),
                        "qa": (run.get("qa") or {}).get("sandbox")},
            "created_at": run.get("created_at"),
        },
        "scores": scores,
        "metrics": {t: _key_metrics(data[t]) for t in techs},
        "charts": chart_files,
    })
    return report_md


def _render_markdown(layout: RunLayout, run: dict, scores: dict, data: dict[str, dict],
                     calibration_raw: Any, chart_files: list[str], chart_note: str) -> str:
    dp = scores["default_profile"]
    tdata = scores["technologies"]
    techs = list(scores.get("ranking") or tdata.keys())
    cats = scores["categories"]
    profiles = [dp] + [p for p in scores["profiles"] if p != dp]
    spec = run.get("spec") or {}
    build_sec, qa_sec = run.get("build") or {}, run.get("qa") or {}
    labels = {t.get("id"): t.get("label") for t in run.get("technologies", []) if isinstance(t, dict)}
    L: list[str] = []
    add = L.append

    add(f"# Agentic development benchmark — {spec.get('name', layout.run_id)}")
    add("")
    add(f"Run `{layout.run_id}` · report generated {util.now_iso()} · "
        f"scores {'calibrated' if scores.get('calibrated') else 'uncalibrated'}")
    add("")

    # ------------------------------------------------------------ metadata
    add("## Run")
    add("")
    reqs = spec.get("requirements") or []
    by_prio: dict[str, int] = {}
    for r in reqs:
        if isinstance(r, dict):
            by_prio[r.get("priority", "MUST")] = by_prio.get(r.get("priority", "MUST"), 0) + 1
    prio_txt = ", ".join(f"{n} {p}" for p, n in sorted(by_prio.items(), key=lambda kv: "MUST SHOULD MAY".find(kv[0])))
    starts = [d["build"].get("started_at") for d in data.values() if d["build"].get("started_at")]
    ends = [d["build"].get("finished_at") for d in data.values() if d["build"].get("finished_at")]
    meta = [
        ["Spec", f"{spec.get('name', '?')} — {len(reqs)} requirements" + (f" ({prio_txt})" if prio_txt else "")],
        ["Technologies", ", ".join(f"{t} ({labels.get(t) or t})" for t in techs) or "none"],
        ["Builder model", f"{build_sec.get('model', '?')}"
                          + (f" (effort {build_sec['effort']})" if build_sec.get("effort") else "")],
        ["QA model", f"{qa_sec.get('model', '?')}"
                     + (f" (effort {qa_sec['effort']})" if qa_sec.get("effort") else "")],
        ["Sandbox", f"build: {build_sec.get('sandbox', '?')}, QA: {qa_sec.get('sandbox', '?')}"],
        ["Run created", run.get("created_at", "?")],
        ["Builds", f"{min(starts)} → {max(ends)}" if starts and ends else "n/a"],
        ["QA started", qa_sec.get("started_at", "n/a")],
        ["Rubric", f"version {scores.get('rubric_version') or '?'}, default profile `{dp}`"],
    ]
    add(_table(["", ""], meta, ["l", "l"]))
    add("")

    # --------------------------------------------------------- leaderboard
    add("## Leaderboard")
    add("")
    header = ["Rank", "Technology"] + [f"{p} (default)" if p == dp else p for p in profiles]
    rows = []
    for t in techs:
        rk = tdata[t].get("rank")
        rows.append([rk if rk is not None else "—", f"**{t}**" if rk == 1 else t]
                    + [_f(tdata[t]["overall"].get(p), 2) for p in profiles])
    add(_table(header, rows, ["r", "l"] + ["r"] * len(profiles)))
    add("")
    add(f"Ranking by the default profile `{dp}`. Overall = weighted mean of the non-null "
        "category scores (0–10).")
    add("")
    if "overall.png" in chart_files:
        add("![Overall score](overall.png)")
        add("")

    # ------------------------------------------------------ category matrix
    add("## Category scores")
    add("")
    header = ["Category", "Source", f"Weight ({dp})"] + techs
    rows = []
    for c in cats:
        src = c["source"] + (f" {c['objective_weight']:g}" if c["source"] == "blend" else "")
        row = [c["name"], src, _f(scores["profiles"][dp].get(c["id"]), 0)]
        for t in techs:
            cell = tdata[t]["categories"].get(c["id"], {})
            txt = _f(cell.get("score"))
            if cell.get("calibration_delta"):
                txt += f" ({cell['calibration_delta']:+.1f} cal.)"
            row.append(txt)
        rows.append(row)
    add(_table(header, rows, ["l", "l", "r"] + ["r"] * len(techs)))
    add("")
    add("Source: `qa` = QA scorecard only, `objective` = computed only, `blend w` = "
        "w·objective + (1−w)·QA. `n/a` = no data (excluded from the overall, weights renormalised).")
    add("")
    add("<details><summary>Objective vs. QA components</summary>")
    add("")
    rows = []
    for c in cats:
        if c["source"] != "blend":
            continue
        for t in techs:
            cell = tdata[t]["categories"].get(c["id"], {})
            rows.append([c["name"], t, _f(cell.get("objective")), _f(cell.get("qa")),
                         _f(cell.get("calibration_delta")), _f(cell.get("score"))])
    add(_table(["Category", "Technology", "Objective", "QA", "Calibration Δ", "Score"], rows,
               ["l", "l", "r", "r", "r", "r"]))
    add("")
    add("</details>")
    add("")
    if "heatmap.png" in chart_files:
        add("![Category heatmap](heatmap.png)")
        add("")

    # ----------------------------------------------------- cost & efficiency
    add("## Cost & efficiency (builder sessions)")
    add("")
    header = ["Technology", "Build status", "Cost", "Input tok", "Output tok", "Cache write",
              "Cache read", "Turns", "Wall clock", "Tool calls", "Tool errors", "LOC", "Files",
              "Test files", "Extensions added"]
    rows = []
    for t in techs:
        b = data[t]["build"]
        tot = b.get("totals") or {}
        art = b.get("artifacts") or {}
        exts = _extensions(b)
        status = b.get("status", "?")
        if b.get("delivery_problems"):
            status += f" ({len(b['delivery_problems'])} delivery problem(s))"
        rows.append([t, status, _usd(tot.get("total_cost_usd")), _int(tot.get("input_tokens")),
                     _int(tot.get("output_tokens")), _int(tot.get("cache_creation_input_tokens")),
                     _int(tot.get("cache_read_input_tokens")), _int(tot.get("num_turns")),
                     _duration(tot.get("wall_clock_s")), _int(tot.get("tool_calls")),
                     _int(tot.get("tool_errors")), _int(art.get("loc_total")), _int(art.get("files")),
                     _int(art.get("test_files")), ", ".join(exts) if exts else "—"])
    add(_table(header, rows, ["l", "l"] + ["r"] * 12 + ["l"]))
    add("")
    if "cost.png" in chart_files:
        add("![Cost vs overall](cost.png)")
        add("")

    # ------------------------------------------------------------- harness
    add("## Shared harness")
    add("")
    rows = []
    for t in techs:
        s = data[t]["summary"] or {}
        acc = s.get("acceptance") or {}
        acc_txt = (f"{acc.get('passed', 0)}/{acc.get('total', 0)}" if acc.get("ran")
                   else _step_status(acc))
        fc = tdata[t]["categories"].get("functional_correctness", {}).get("details", {})
        if fc.get("excluded_tests"):
            acc_txt += f" ({len(fc['excluded_tests'])} excluded)"
        rows.append([t, _step_status(s.get("setup")) if (s.get("setup") or {}).get("ran") else "—",
                     _step_status(s.get("build")) if s else "no harness results",
                     _step_status(s.get("builder_tests")) if s else "—", acc_txt,
                     _step_status(s.get("perf")) if s else "—"])
    add(_table(["Technology", "Setup", "Clean build", "Builder tests", "Acceptance (passed/total)",
                "Perf suite"], rows, ["l"] * 6))
    add("")
    perf_rows = _perf_rows(techs, data)
    if perf_rows:
        add("### Performance & resource metrics")
        add("")
        add(_table(["Metric", "Kind", "Unit", "Better"] + techs, perf_rows,
                   ["l", "l", "l", "l"] + ["r"] * len(techs)))
        add("")
        add("Best value per metric in **bold**; `—` = not produced (scores 0 on that metric).")
        add("")

    # ------------------------------------------------------ per technology
    add("## Technologies")
    add("")
    for t in techs:
        _tech_section(L, layout, t, labels.get(t), tdata[t], data[t], dp)

    # ---------------------------------------------------------- calibration
    add("## Calibration")
    add("")
    cal = scores.get("calibration") or {}
    if not cal.get("applied"):
        add("No calibration was applied" + (" (single technology)." if len(techs) < 2 else
                                             " (no calibration.json)."))
        add("")
    else:
        if cal.get("commentary"):
            add(cal["commentary"].strip())
            add("")
        adj_rows = []
        raw_adj = calibration_raw.get("adjustments", []) if isinstance(calibration_raw, dict) else []
        for a in raw_adj if isinstance(raw_adj, list) else []:
            if not isinstance(a, dict):
                continue
            t, c = a.get("technology"), a.get("category")
            applied = (tdata.get(t, {}).get("categories", {}).get(c, {}) or {}).get("calibration_delta")
            req = a.get("delta")
            ok = isinstance(applied, (int, float)) and (applied != 0 or req == 0)
            adj_rows.append([t, c, f"{req:+.1f}" if isinstance(req, (int, float)) else str(req),
                             f"{applied:+.1f}" if ok else "ignored", a.get("reason", "")])
        if adj_rows:
            add(f"Adjustments (each clamped to ±{cal.get('max_delta', 2):g}, applied to the QA component):")
            add("")
            add(_table(["Technology", "Category", "Requested Δ", "Applied Δ (total)", "Reason"], adj_rows,
                       ["l", "l", "r", "r", "l"]))
            add("")
        else:
            add("No score adjustments.")
            add("")
        excl = cal.get("harness_exclusions") or []
        if excl:
            add("Harness tests excluded for every technology:")
            add("")
            for e in excl:
                add(f"- `{e.get('test_id')}` — {e.get('reason', '')}".rstrip(" —"))
            add("")

    # ------------------------------------------------------------- warnings
    add("## Warnings")
    add("")
    warns = list(scores.get("warnings") or [])
    if chart_note:
        warns.append(chart_note)
    if warns:
        for w in warns:
            add(f"- {w}")
    else:
        add("None.")
    add("")
    for n in scores.get("notes") or []:
        add(f"> {n}")
        add("")

    # ---------------------------------------------------------- methodology
    add("## Methodology")
    add("")
    add(_METHODOLOGY.format(dp=dp, profiles=", ".join(f"`{p}`" for p in profiles)))
    add("")
    return "\n".join(L).rstrip() + "\n"


def _perf_rows(techs: list[str], data: dict[str, dict]) -> list[list[str]]:
    meta: dict[str, dict] = {}
    order: list[str] = []
    vals: dict[str, dict[str, Any]] = {t: {} for t in techs}
    for t in techs:
        perf = data[t]["perf"]
        for m in (perf.get("metrics") if isinstance(perf, dict) else None) or []:
            if not isinstance(m, dict) or not m.get("name"):
                continue
            if m["name"] not in meta:
                meta[m["name"]] = m
                order.append(m["name"])
            vals[t][m["name"]] = m.get("value")
    rows = []
    for name in order:
        m = meta[name]
        better = m.get("better", "lower")
        nums = [v for v in (vals[t].get(name) for t in techs) if isinstance(v, (int, float))
                and not isinstance(v, bool)]
        best = (min(nums) if better == "lower" else max(nums)) if nums else None
        row = [name, m.get("kind", ""), m.get("unit", ""), better]
        for t in techs:
            v = vals[t].get(name)
            txt = _metric(v)
            if best is not None and v == best and len(techs) > 1:
                txt = f"**{txt}**"
            row.append(txt)
        rows.append(row)
    return rows


def _tech_section(L: list[str], layout: RunLayout, tech: str, label: str | None, tscore: dict,
                  inp: dict, dp: str) -> None:
    add = L.append
    card = inp["scorecard"] if isinstance(inp["scorecard"], dict) else {}
    build = inp["build"]
    rank = tscore.get("rank")
    add(f"### {tech}" + (f" — {label}" if label and label != tech else ""))
    add("")
    add(f"Rank {rank if rank is not None else '—'} · overall ({dp}) "
        f"{_f(tscore['overall'].get(dp), 2)} · build {build.get('status', '?')}")
    add("")
    if card.get("summary"):
        add(str(card["summary"]).strip())
        add("")
    elif not card:
        add("_No QA scorecard: this technology is scored on objective data only._")
        add("")
    for key, title in (("strengths", "Strengths"), ("weaknesses", "Weaknesses")):
        items = [i for i in card.get(key) or [] if isinstance(i, str) and i.strip()]
        if items:
            add(f"**{title}**")
            add("")
            for i in items:
                add(f"- {i.strip()}")
            add("")
    issues = [i for i in card.get("issues") or [] if isinstance(i, dict)]
    issues.sort(key=lambda i: SEVERITY_ORDER.get(i.get("severity"), 9))
    if issues:
        add(f"**Top issues** ({len(issues)} total)")
        add("")
        for i in issues[:MAX_ISSUES]:
            details = util.truncate(str(i.get("details", "")).strip().replace("\n", " "), 240)
            line = f"- **{i.get('severity', '?')}** [{i.get('category', '?')}] {i.get('title', '')}"
            if details:
                line += f" — {details}"
            add(line)
        add("")
    reqs = [r for r in card.get("requirements") or [] if isinstance(r, dict)]
    if reqs:
        counts: dict[str, int] = {}
        for r in reqs:
            counts[r.get("status", "?")] = counts.get(r.get("status", "?"), 0) + 1
        not_ok = [f"{r.get('id')} ({r.get('status')})" for r in reqs if r.get("status") != "pass"]
        add("**Requirements**: " + ", ".join(f"{n} {s}" for s, n in counts.items())
            + (f" — not passing: {', '.join(not_ok)}" if not_ok else ""))
        add("")
    probe = card.get("extensibility_probe") if isinstance(card.get("extensibility_probe"), dict) else None
    diff = inp.get("probe_diff") if isinstance(inp.get("probe_diff"), dict) else None
    if probe or diff:
        parts = []
        if probe:
            state = ("succeeded" if probe.get("succeeded") else "failed") if probe.get("attempted") \
                else "not attempted"
            parts.append(f"{state}, difficulty **{probe.get('difficulty', '?')}**")
        if diff:
            parts.append(f"diff: {diff.get('files_changed', 0)} files, +{diff.get('insertions', 0)} "
                         f"−{diff.get('deletions', 0)}")
        add("**Extensibility probe**: " + "; ".join(parts))
        if probe and probe.get("summary"):
            add("")
            add(f"> {str(probe['summary']).strip()}")
        add("")
    exts = _extensions(build)
    if exts:
        add(f"**Builder self-extension**: {', '.join(exts)}")
        add("")
    if build.get("delivery_problems"):
        add("**Delivery problems**: " + "; ".join(str(p) for p in build["delivery_problems"]))
        add("")
    if inp.get("qa_report_exists"):
        add(f"Full QA report: [QA_REPORT.md]({_rel(layout.qa_report(tech), layout.report_dir)})")
        add("")


_METHODOLOGY = """\
* **Pipeline.** Each technology was built by one isolated, fully autonomous Claude Code
  session (one shot, no human input) from the same `SPEC.md`, prompts, toolkit and limits.
  QA ran separately: one shared black-box harness written from the spec alone, run
  deterministically against every build, then one QA agent per technology (exploratory,
  invalid-input and stress testing, code review, a change-request probe) wrote a scorecard
  with evidence, and a calibration pass compared all scorecards side by side.
* **Category scores (0–10).** `objective` categories are computed from measurements;
  `qa` categories come from the QA scorecard; `blend w` categories mix both
  (`w·objective + (1−w)·QA`; one side alone if the other is missing).
  Requirements completeness uses the scorecard's requirement matrix weighted by priority
  (MUST 3, SHOULD 2, MAY 1; pass 1, partial 0.5); functional correctness the harness pass rate
  (0 if the clean build failed); operability 10/5/0 for clean build + valid delivery /
  build with delivery problems / failed build.
* **Relative scores.** Performance, resource usage, token cost and agent efficiency are
  relative to the best technology in this run: the best scores 10 and every doubling costs
  a fixed number of points (`points_per_doubling`). A metric a technology failed to produce
  scores 0. Agent efficiency averages relative wall clock, relative turns and tool success
  rate, capped when the build did not succeed.
* **Calibration.** Adjustments are clamped and apply only to the QA component; harness
  tests the calibrator judged broken are excluded from every technology's pass rate.
* **Overall.** Weighted mean of the non-null category scores per profile ({profiles});
  ranking by `{dp}`. Weights are in `rubric/rubric.toml`.
* **Limitations.** A single run per technology gives no variance estimate: differences of
  a few tenths are within noise, so repeat runs before drawing firm conclusions. QA-judged
  categories are LLM judgements (evidence-backed, calibrated, but still subjective). Relative
  scores depend on which technologies are in the run, so overall scores are only comparable
  within one run. Results depend on the spec, the models and the limits used.
"""
