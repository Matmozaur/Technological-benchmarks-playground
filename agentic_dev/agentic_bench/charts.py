"""Stdlib SVG charts for the run report (no dependencies).

Every chart is a standalone SVG with its own light/dark styles, so the same file
works as an image in report.md and inline in report.html. A technology keeps one
color in every chart (fixed categorical slots in run order, never cycled). Bars
carry their value at the tip; the best technology's row label is bold; every mark
has a hover tooltip (<title>) with the exact value and the ratio to the best.
"""
from __future__ import annotations

import math
from html import escape

FONT = 'system-ui,-apple-system,"Segoe UI",sans-serif'
LIGHT = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
DARK = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]
NEUTRAL = ("#8a8a8a", "#8a8a8a")   # technologies past the eighth slot, and scatter dots past three series

STYLE = (
    "<style>"
    f".t{{fill:#191919;font:600 13px {FONT}}}.l{{fill:#191919;font:12px {FONT}}}.lb{{font-weight:700}}"
    f".s{{fill:#666666;font:12px {FONT}}}.v{{fill:#191919;font:12px {FONT};font-variant-numeric:tabular-nums}}"
    ".base{stroke:#c2c2c2;stroke-width:1}.grid{stroke:#e7e7e7;stroke-width:1}.ring{stroke:#ffffff;stroke-width:2}"
    ".hit{fill:transparent}.row:hover .hit{fill:rgba(127,127,127,.10)}.cn{fill:#8a8a8a}"
    + "".join(f".c{i + 1}{{fill:{c}}}" for i, c in enumerate(LIGHT))
    + "@media (prefers-color-scheme:dark){.t,.l,.v{fill:#efefef}.s{fill:#9c9c9c}.base{stroke:#474747}"
      ".grid{stroke:#303030}.ring{stroke:#191919}"
    + "".join(f".c{i + 1}{{fill:{c}}}" for i, c in enumerate(DARK))
    + "}</style>"
)

PANEL_W, LABEL_W, VALUE_W = 480, 168, 76
ROW_H, BAR_H, HEAD_H, FOOT_H = 26, 14, 46, 10
GAP = 28


def color_class(index: int) -> str:
    return f"c{index + 1}" if index < len(LIGHT) else "cn"


def fmt(v, unit: str = "") -> str:
    """Compact, unit-aware number formatting shared by charts and tables."""
    if v is None:
        return "–"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if not isinstance(v, (int, float)):
        return str(v)
    if unit == "%":
        return f"{v:.0f}%" if float(v).is_integer() else f"{v:.1f}%"
    if unit == "/10":
        return f"{v:g}"
    if unit == "$":
        return f"${v:,.2f}"
    if unit in ("x", "×"):
        return f"{v:.2f}×"
    a = abs(v)
    if a >= 1e6:
        s = f"{v / 1e6:.1f}M"
    elif a >= 1e4:
        s = f"{v / 1e3:.0f}K"
    elif a >= 100 or float(v).is_integer():
        s = f"{v:,.0f}"
    elif a >= 10:
        s = f"{v:.1f}"
    else:
        s = f"{v:.3g}"
    return s if unit in ("", "tokens", "lines") else f"{s} {unit}"


def nice_ticks(top: float, n: int = 4) -> list[float]:
    """Round tick values from 0 to at least `top` (steps of 1, 2, 2.5 or 5 × 10^k)."""
    if top <= 0:
        return [0.0, 1.0]
    raw = top / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(k * mag for k in (1, 2, 2.5, 5, 10) if k * mag >= raw)
    return [i * step for i in range(int(math.ceil(top / step - 1e-9)) + 1)]


def _fit(text: str, width: float, char_w: float = 7.4) -> str:
    """Truncate to roughly `width` px at 12px (bold-safe estimate), with an ellipsis."""
    n = max(4, int(width / char_w))
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _bar(x: float, y: float, w: float, h: float, cls: str) -> str:
    """Horizontal bar: square at the baseline, 4px rounded data end."""
    if w <= 0:
        return ""
    r = min(4.0, w, h / 2)
    return (f'<path class="{cls}" d="M{x:.1f},{y:.1f}h{w - r:.1f}a{r},{r} 0 0 1 {r},{r}v{h - 2 * r:.1f}'
            f'a{r},{r} 0 0 1 {-r},{r}h{-(w - r):.1f}z"/>')


def panel_height(n: int) -> int:
    return HEAD_H + n * ROW_H + FOOT_H


def bar_panel(m: dict, techs: list[str], labels: dict[str, str]) -> str:
    """Inner SVG content (no <svg> wrapper) of one horizontal-bar panel for metric `m`."""
    vals = m["values"]
    nums = [float(vals[t]) for t in techs if isinstance(vals.get(t), (int, float)) and not isinstance(vals.get(t), bool)]
    top = m.get("scale_max") or (max(nums) if nums else 1.0) or 1.0
    better = {"lower": "lower is better", "higher": "higher is better"}.get(m.get("better") or "", "")
    sub = " · ".join(x for x in (m.get("unit") if m.get("unit") not in ("", "%", "/10", "x") else "", better,
                                 "bold = best" if m.get("best") and len(m["best"]) < len(techs) else "") if x)
    out = [f'<text class="t" x="0" y="16">{escape(m["name"])}</text>',
           f'<text class="s" x="0" y="34">{escape(sub)}</text>']
    x0, span = LABEL_W, PANEL_W - LABEL_W - VALUE_W
    for i, t in enumerate(techs):
        y = HEAD_H + i * ROW_H
        v = vals.get(t)
        best = t in (m.get("best") or [])
        label = labels.get(t, t)
        tip = f"{label}: {fmt(v, m.get('unit', ''))}"
        if (m.get("detail") or {}).get(t):
            tip += f" ({m['detail'][t]})"
        if best and len(m["best"]) < len(techs):
            tip += " · best"
        elif t in (m.get("ratio") or {}):
            tip += f" · ×{m['ratio'][t]:g} vs best"
        out.append(f'<g class="row"><title>{escape(tip)}</title>'
                   f'<rect class="hit" x="0" y="{y}" width="{PANEL_W}" height="{ROW_H}"/>')
        short = _fit(label, LABEL_W - 14)
        out.append(f'<text class="l{" lb" if best and len(m["best"]) < len(techs) else ""}" x="{x0 - 8}" '
                   f'y="{y + ROW_H / 2 + 4}" text-anchor="end">{escape(short)}</text>')
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            w = max(0.0, min(1.0, float(v) / top)) * span
            out.append(_bar(x0, y + (ROW_H - BAR_H) / 2, w, BAR_H, color_class(i)))
            out.append(f'<text class="v" x="{x0 + w + 6:.1f}" y="{y + ROW_H / 2 + 4}">{escape(fmt(v, m.get("unit", "")))}</text>')
        else:
            out.append(f'<text class="s" x="{x0 + 6}" y="{y + ROW_H / 2 + 4}">not measured</text>')
        out.append("</g>")
    out.append(f'<line class="base" x1="{x0}" x2="{x0}" y1="{HEAD_H - 2}" y2="{HEAD_H + len(techs) * ROW_H + 2}"/>')
    return "".join(out)


def grid(metrics: list[dict], techs: list[str], labels: dict[str, str], cols: int = 2) -> str | None:
    """Small multiples: one bar panel per numeric metric, `cols` per row, as one standalone SVG."""
    charted = [m for m in metrics if any(isinstance(v, (int, float)) and not isinstance(v, bool)
                                         for v in m["values"].values())]
    if not charted:
        return None
    cols = max(1, min(cols, len(charted)))
    ph = panel_height(len(techs))
    rows = math.ceil(len(charted) / cols)
    w, h = cols * PANEL_W + (cols - 1) * GAP, rows * ph + (rows - 1) * GAP
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img">',
             STYLE]
    for k, m in enumerate(charted):
        x, y = (k % cols) * (PANEL_W + GAP), (k // cols) * (ph + GAP)
        parts.append(f'<svg x="{x}" y="{y}" width="{PANEL_W}" height="{ph}" overflow="visible">'
                     f'{bar_panel(m, techs, labels)}</svg>')
    parts.append("</svg>")
    return "".join(parts)


def scatter(xm: dict, ym: dict, techs: list[str], labels: dict[str, str], title: str) -> str | None:
    """One dot per technology, direct-labeled; x and y each on their own single axis."""
    pts = [(t, float(xm["values"][t]), float(ym["values"][t])) for t in techs
           if isinstance(xm["values"].get(t), (int, float)) and isinstance(ym["values"].get(t), (int, float))]
    if not pts:
        return None
    w, h, left, right, top, bottom = 988, 340, 56, 190, 48, 40
    pw, ph = w - left - right, h - top - bottom
    xt = nice_ticks(max(p[1] for p in pts) * 1.05)
    yt = [ym["scale_max"] * k / 4 for k in range(5)] if ym.get("scale_max") else nice_ticks(max(p[2] for p in pts) * 1.05)
    xmax, ymax = xt[-1], yt[-1]
    sx = lambda v: left + v / xmax * pw  # noqa: E731
    sy = lambda v: top + ph - v / ymax * ph  # noqa: E731
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img">',
             STYLE, f'<text class="t" x="0" y="16">{escape(title)}</text>',
             f'<text class="s" x="0" y="34">{escape(xm["name"])} ({xm.get("better")} is better) against '
             f'{escape(ym["name"])} ({ym.get("better")} is better)</text>']
    for v in yt:
        parts.append(f'<line class="grid" x1="{left}" x2="{left + pw}" y1="{sy(v):.1f}" y2="{sy(v):.1f}"/>'
                     f'<text class="s" x="{left - 8}" y="{sy(v) + 4:.1f}" text-anchor="end">{escape(fmt(v, ym.get("unit", "")))}</text>')
    for v in xt:
        parts.append(f'<text class="s" x="{sx(v):.1f}" y="{top + ph + 20}" text-anchor="middle">{escape(fmt(v, xm.get("unit", "")))}</text>')
    parts.append(f'<line class="base" x1="{left}" x2="{left + pw}" y1="{top + ph}" y2="{top + ph}"/>'
                 f'<text class="s" x="{left + pw}" y="{h - 4}" text-anchor="end">{escape(xm["name"])}</text>')
    used: list[tuple[float, float]] = []
    for t, xv, yv in sorted(pts, key=lambda p: -p[2]):
        i = techs.index(t)
        cls = color_class(i) if len(techs) <= 3 else "cn"
        cx, cy = sx(xv), sy(yv)
        ly = cy + 4
        while any(abs(ly - uy) < 14 and abs(cx - ux) < 120 for ux, uy in used):
            ly += 14
        used.append((cx, ly))
        tip = f"{labels.get(t, t)}: {fmt(xv, xm.get('unit', ''))}, {fmt(yv, ym.get('unit', ''))}"
        parts.append(f'<g class="row"><title>{escape(tip)}</title>'
                     f'<circle class="hit" cx="{cx:.1f}" cy="{cy:.1f}" r="12"/>'
                     f'<circle class="{cls} ring" cx="{cx:.1f}" cy="{cy:.1f}" r="5"/>'
                     f'<text class="l" x="{cx + 10:.1f}" y="{ly:.1f}">{escape(labels.get(t, t))}</text></g>')
    parts.append("</svg>")
    return "".join(parts)


def legend(techs: list[str], labels: dict[str, str]) -> str:
    """HTML legend: a color swatch beside each technology name (text stays in text ink).
    Relies on the chart classes, which any inline chart SVG on the page defines."""
    items = "".join(f'<span class="key"><svg width="12" height="12" aria-hidden="true">'
                    f'<rect class="{color_class(i)}" width="12" height="12" rx="3"/></svg>{escape(labels.get(t, t))}</span>'
                    for i, t in enumerate(techs))
    return f'<div class="legend">{items}</div>'
