"""Hand-rolled SVG charts: no JS needed to read them, so they render in any browser.

Mark specs follow the dataviz rules: 2 px lines with round joins, >= 8 px end dots with a
2 px surface ring, hairline solid gridlines, columns <= 24 px with a 4 px rounded data end
and square baseline, 2 px surface gap between adjacent columns, one y-axis only.
Gaps in the data break the line (no interpolation across outages).
"""
from __future__ import annotations

import html
import json
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

SURFACE = "#ffffff"
GRID = "#e2e8f0"
AXIS_TEXT = "#475569"
TEXT = "#0f172a"

W, H = 960, 250
ML, MR, MT, MB = 52, 92, 26, 30


@dataclass
class Series:
    name: str
    color: str
    t: pd.DatetimeIndex        # tz-aware (local) index
    y: np.ndarray


def nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if not np.isfinite(lo) or not np.isfinite(hi):
        return [0, 1]
    if hi - lo < 1e-9:
        lo, hi = lo - 1, hi + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = min((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw), default=10 * mag)
    start = math.floor(lo / step) * step
    ticks, v = [], start
    while v <= hi + step * 0.5:
        ticks.append(round(v, 10))
        v += step
        if ticks[-1] >= hi:
            break
    return ticks


def _fmt(v: float, decimals: int) -> str:
    return f"{v:.{decimals}f}".replace("-", "−").replace(".", ",")


def _esc(s) -> str:
    return html.escape(str(s), quote=True)


def line_chart(chart_id: str, series: list[Series], t0: pd.Timestamp, t1: pd.Timestamp,
               unit: str, decimals: int, aria: str, zero_floor: bool = False) -> str:
    allv = np.concatenate([s.y[np.isfinite(s.y)] for s in series] or [np.array([])])
    if allv.size == 0:
        return f'<p class="nodata">Geen gegevens in deze periode.</p>'
    lo, hi = float(allv.min()), float(allv.max())
    pad = (hi - lo) * 0.06 or 1.0
    if zero_floor and lo > -20:
        ticks = nice_ticks(0.0, hi + pad)      # quantities that cannot be negative start at 0
    else:
        ticks = nice_ticks(lo - pad, hi + pad)
    y0, y1 = ticks[0], ticks[-1]
    pw, ph = W - ML - MR, H - MT - MB
    tspan = (t1 - t0).total_seconds()

    def X(t):
        return ML + (t - t0).total_seconds() / tspan * pw

    def Y(v):
        return MT + (1 - (v - y0) / (y1 - y0)) * ph

    out = [f'<svg id="{chart_id}" class="chart" viewBox="0 0 {W} {H}" width="100%" '
           f'role="img" aria-label="{_esc(aria)}" preserveAspectRatio="xMinYMin meet" '
           f'xmlns="http://www.w3.org/2000/svg">']
    # grid + y labels
    for v in ticks:
        yy = Y(v)
        out.append(f'<line x1="{ML}" x2="{W - MR}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="{GRID}" stroke-width="1"/>')
        out.append(f'<text x="{ML - 8}" y="{yy + 4:.1f}" text-anchor="end" class="tick">{_fmt(v, _tick_dec(ticks))}</text>')
    out.append(f'<text x="{ML - 8}" y="{MT - 12}" text-anchor="end" class="unit">{_esc(unit)}</text>')
    # x ticks: local midnights (+ noon if short window)
    out.extend(_x_ticks(t0, t1, X))
    # series
    ends = []
    for s in series:
        xs = np.array([X(t) for t in s.t])
        ys = np.array([Y(v) if np.isfinite(v) else np.nan for v in s.y])
        d = _path(xs, ys)
        if d:
            out.append(f'<path d="{d}" fill="none" stroke="{s.color}" stroke-width="2" '
                       f'stroke-linejoin="round" stroke-linecap="round"/>')
        ok = np.where(np.isfinite(s.y))[0]
        if ok.size:
            i = ok[-1]
            ends.append((ys[i], xs[i], s, s.y[i]))
    # end dots + selective end labels (only when they don't collide)
    for yy, xx, s, v in ends:
        out.append(f'<circle cx="{xx:.1f}" cy="{yy:.1f}" r="4" fill="{s.color}" stroke="{SURFACE}" stroke-width="2"/>')
    ys_sorted = sorted(e[0] for e in ends)
    collide = any(b - a < 15 for a, b in zip(ys_sorted, ys_sorted[1:]))
    if not collide:
        for yy, xx, s, v in ends:
            out.append(f'<text x="{W - MR + 8}" y="{yy + 4:.1f}" class="endlabel">{_fmt(v, decimals)} {_esc(unit)}</text>')
    # hover layer (progressive enhancement, see static/dashboard.js)
    out.append(f'<line class="xhair" x1="0" x2="0" y1="{MT}" y2="{H - MB}" stroke="{AXIS_TEXT}" stroke-width="1" visibility="hidden"/>')
    out.append(f'<rect class="hit" x="{ML}" y="{MT}" width="{pw}" height="{ph}" fill="transparent"/>')
    out.append('</svg>')
    payload = {
        "x0": ML, "pw": pw, "w": W, "t0": int(t0.value // 10**6), "t1": int(t1.value // 10**6),
        "unit": unit, "dec": decimals,
        "t": [int(t.value // 10**6) for t in series[0].t] if series else [],
        "s": [{"n": s.name, "c": s.color,
               "y": [None if not np.isfinite(v) else round(float(v), decimals) for v in s.y]}
              for s in series],
    }
    out.append(f'<script type="application/json" id="{chart_id}-data">'
               f'{_json_for_script(payload)}</script>')
    return "\n".join(out)


def column_chart(chart_id: str, categories: list[str], series: list[Series], unit: str,
                 decimals: int, aria: str) -> str:
    """Grouped columns: categories on x (e.g. days), one column per series."""
    vals = np.array([s.y for s in series], dtype=float)  # (n_series, n_cat)
    finite = vals[np.isfinite(vals)]
    hi = float(finite.max()) if finite.size else 1.0
    ticks = nice_ticks(0, max(hi, 1.0))
    y1 = ticks[-1]
    pw, ph = W - ML - MR, H - MT - MB
    n_cat, n_s = len(categories), len(series)
    band = pw / max(n_cat, 1)
    bw = min(24.0, (band * 0.7 - 2 * (n_s - 1)) / max(n_s, 1))
    group_w = n_s * bw + 2 * (n_s - 1)

    def Y(v):
        return MT + (1 - v / y1) * ph

    out = [f'<svg id="{chart_id}" class="chart" viewBox="0 0 {W} {H}" width="100%" role="img" '
           f'aria-label="{_esc(aria)}" xmlns="http://www.w3.org/2000/svg">']
    for v in ticks:
        yy = Y(v)
        out.append(f'<line x1="{ML}" x2="{W - MR}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="{GRID}" stroke-width="1"/>')
        out.append(f'<text x="{ML - 8}" y="{yy + 4:.1f}" text-anchor="end" class="tick">{_fmt(v, _tick_dec(ticks))}</text>')
    out.append(f'<text x="{ML - 8}" y="{MT - 12}" text-anchor="end" class="unit">{_esc(unit)}</text>')
    base = Y(0)
    for ci, cat in enumerate(categories):
        gx = ML + ci * band + (band - group_w) / 2
        out.append(f'<text x="{ML + ci * band + band / 2:.1f}" y="{H - MB + 18}" text-anchor="middle" class="tick">{_esc(cat)}</text>')
        for si, s in enumerate(series):
            v = vals[si, ci]
            x = gx + si * (bw + 2)
            tip = f"{s.name}, {cat}: " + ("geen gegevens" if not np.isfinite(v) else f"{_fmt(v, decimals)} {unit}")
            if not np.isfinite(v) or v <= 0:
                # zero/missing draws nothing; keep a hit target for the tooltip
                out.append(f'<rect class="bar-hit" x="{x:.1f}" y="{MT}" width="{bw:.1f}" height="{ph}" fill="transparent"><title>{_esc(tip)}</title></rect>')
                continue
            top = Y(v)
            hgt = base - top
            r = min(4.0, hgt, bw / 2)
            # rounded top, square baseline
            d = (f"M{x:.1f},{base:.1f} V{top + r:.1f} Q{x:.1f},{top:.1f} {x + r:.1f},{top:.1f} "
                 f"H{x + bw - r:.1f} Q{x + bw:.1f},{top:.1f} {x + bw:.1f},{top + r:.1f} V{base:.1f} Z")
            out.append(f'<g class="bar"><path d="{d}" fill="{s.color}"/>'
                       f'<rect x="{x:.1f}" y="{MT}" width="{bw:.1f}" height="{ph}" fill="transparent">'
                       f'<title>{_esc(tip)}</title></rect></g>')
    out.append(f'<line x1="{ML}" x2="{W - MR}" y1="{base:.1f}" y2="{base:.1f}" stroke="{AXIS_TEXT}" stroke-width="1"/>')
    out.append('</svg>')
    return "\n".join(out)


def _tick_dec(ticks):
    step = abs(ticks[1] - ticks[0]) if len(ticks) > 1 else 1
    return 0 if step >= 1 else (1 if step >= 0.1 else 2)


def _path(xs, ys) -> str:
    parts, pen = [], False
    for x, y in zip(xs, ys):
        if not np.isfinite(y):
            pen = False
            continue
        parts.append(f"{'L' if pen else 'M'}{x:.1f},{y:.1f}")
        pen = True
    return " ".join(parts)


DAYS_NL = ["ma", "di", "wo", "do", "vr", "za", "zo"]


def _x_ticks(t0, t1, X):
    out = []
    span_h = (t1 - t0).total_seconds() / 3600
    step = pd.Timedelta(hours=6) if span_h <= 48 else pd.Timedelta(days=1)
    t = t0.floor("D")
    while t <= t1:
        if t >= t0:
            xx = X(t)
            midnight = t.hour == 0
            out.append(f'<line x1="{xx:.1f}" x2="{xx:.1f}" y1="{MT}" y2="{H - MB}" stroke="{GRID}" stroke-width="1"/>')
            lab = f"{DAYS_NL[t.weekday()]} {t.day}" if midnight else t.strftime("%H:%M")
            out.append(f'<text x="{xx:.1f}" y="{H - MB + 18}" text-anchor="middle" class="tick">{lab}</text>')
        t += step
    return out


def _json_for_script(obj) -> str:
    # safe inside <script>: escape </ and HTML-significant chars
    return (json.dumps(obj, separators=(",", ":"), ensure_ascii=True)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
