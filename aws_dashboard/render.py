"""Render the static site: index.html + CSV downloads + style/script."""
from __future__ import annotations

import html
import shutil
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Config
from .pipeline import StationData
from .roles import ROLES, UNIT_SYMBOL
from .svgchart import DAYS_NL, Series, column_chart, line_chart

# Rijkshuisstijl communicatiekleuren (rijkshuisstijl.nl, "Kleuren specificaties").
# Station hues validated as a categorical pair (light surface): CVD ΔE 22, normal ΔE 33.
STATION_COLORS = ["#01689b",  # donkerblauw
                  "#e17000"]  # oranje
LINTBLAUW = "#154273"

CHART_ORDER = ["air_temperature", "dewpoint", "relative_humidity", "wbgt", "globe_temperature",
               "global_radiation", "wind_speed", "pressure"]
TILE_ORDER = ["air_temperature", "relative_humidity", "wbgt", "wind_speed", "pressure",
              "global_radiation", "precipitation_24h"]
COMPASS = ["N", "NNO", "NO", "ONO", "O", "OZO", "ZO", "ZZO", "Z", "ZZW", "ZW", "WZW",
           "W", "WNW", "NW", "NNW"]


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def fmt(v, dec) -> str:
    if v is None or not np.isfinite(v):
        return "–"
    return f"{v:.{dec}f}".replace("-", "−").replace(".", ",")


def build(cfg: Config, stations: list[StationData], out_dir: str | Path,
          now: datetime | None = None) -> Path:
    if len(stations) > len(STATION_COLORS):
        raise ValueError("more stations than validated colours; extend STATION_COLORS "
                         "and re-run the palette validator")
    now = now or datetime.now(timezone.utc)
    tz = cfg.timezone
    out = Path(out_dir)
    (out / "data").mkdir(parents=True, exist_ok=True)
    static = Path(__file__).with_name("static")
    for f in ("style.css", "dashboard.js"):
        shutil.copy(static / f, out / f)
    (out / ".nojekyll").write_text("")

    colors = {sd.cfg.key: STATION_COLORS[i] for i, sd in enumerate(stations)}
    t1 = pd.Timestamp(now).tz_convert(tz)
    t0 = t1 - pd.Timedelta(days=cfg.window_days)

    # downloads: raw window per station, UTC timestamps, canonical units
    for sd in stations:
        df = sd.raw.copy()
        df.index = df.index.strftime("%Y-%m-%dT%H:%M:%SZ")
        df.columns = [f"{c} [{ROLES[c].unit}]" for c in df.columns]
        df.to_csv(out / "data" / f"{sd.cfg.key}.csv", index_label="time_utc_interval_end",
                  float_format="%.3f")

    newest = [sd.last_ts for sd in stations if sd.last_ts is not None]
    stale_banner = ""
    if not newest or (pd.Timestamp(now) - max(newest)).total_seconds() > cfg.stale_after_minutes * 60:
        when = (max(newest).tz_convert(tz).strftime("%d-%m-%Y %H:%M") if newest else "nooit")
        stale_banner = (f'<div class="status warning" role="status"><span class="icon" aria-hidden="true">⚠</span>'
                        f'<strong>Gegevens niet actueel.</strong> Laatste meting: {esc(when)}.</div>')

    body = [f'<header class="top"><div class="lint" aria-hidden="true"></div><div>'
            f'<h1>{esc(cfg.title)}</h1>'
            + (f'<p class="sub">{esc(cfg.subtitle)}</p>' if cfg.subtitle else "")
            + f'</div><p class="updated">Bijgewerkt {esc(t1.strftime("%d-%m-%Y %H:%M"))} '
              f'({esc(_tzname(t1))})</p></header>',
            '<main>', stale_banner,
            # Checked again in the browser: if the scheduled builds stop, this frozen page
            # must still say it is out of date (static/dashboard.js).
            (f'<div id="stale-client" class="status warning" role="status" style="display:none" '
             f'data-last="{int(max(newest).value // 10**6) if newest else 0}" '
             f'data-limit="{cfg.stale_after_minutes}" data-server="{1 if stale_banner else 0}"></div>')]

    # ---- current conditions
    body.append('<section class="now"><h2>Actueel</h2><div class="stations">')
    for sd in stations:
        body.append(_station_card(sd, colors[sd.cfg.key], now, cfg))
    body.append('</div></section>')

    # ---- charts
    body.append(f'<section class="charts"><h2>Afgelopen {cfg.window_days:g} dagen</h2>')
    idx = pd.DatetimeIndex([], tz="UTC")
    for sd in stations:
        idx = idx.union(sd.plot.index)
    for role_key in CHART_ORDER:
        if not any(role_key in sd.plot.columns and sd.plot[role_key].notna().any() for sd in stations):
            continue
        role = ROLES[role_key]
        unit = UNIT_SYMBOL[role.unit]
        have = [sd for sd in stations if role_key in sd.plot.columns]   # station has the instrument
        series = [Series(sd.cfg.name, colors[sd.cfg.key], idx.tz_convert(tz),
                         sd.plot[role_key].reindex(idx).to_numpy(dtype=float)) for sd in have]
        res = ", ".join(sorted({sd.plot_freq for sd in stations}))
        body.append(f'<figure class="card"><figcaption><h3>{esc(role.label["nl"])}</h3>'
                    f'<span class="meta">{esc(res)}-gemiddelden</span>{_legend(have, colors, "line")}</figcaption>'
                    + line_chart(f"c-{role_key}", series, t0, t1, unit, role.decimals,
                                 f'{role.label["nl"]} per station, afgelopen {cfg.window_days:g} dagen',
                                 zero_floor=role_key in ("global_radiation", "wind_speed"))
                    + '<div class="tooltip" hidden style="display:none"></div></figure>')
    # precipitation daily totals
    if any("precipitation" in sd.raw for sd in stations):
        days = pd.date_range(t0.floor("D"), t1.floor("D"), freq="D")
        cats = [f"{DAYS_NL[d.weekday()]} {d.day}" for d in days]
        series = []
        rain_st = [sd for sd in stations if "precipitation" in sd.raw]
        for sd in rain_st:
            if "precipitation" in sd.raw:
                daily = (sd.raw["precipitation"].tz_convert(tz)
                         .resample("D").sum(min_count=1).reindex(days))
                y = daily.to_numpy(dtype=float)
            else:
                y = np.full(len(days), np.nan)
            series.append(Series(sd.cfg.name, colors[sd.cfg.key], days, y))
        rect_legend = _legend(rain_st, colors, 'rect')
        body.append('<figure class="card"><figcaption><h3>Neerslag per dag</h3>'
                    '<span class="meta">dagsom, lokale kalenderdag; eerste en laatste dag onvolledig</span>'
                    f'{rect_legend}</figcaption>'
                    + column_chart("c-precip", cats, series, "mm", 1, "Neerslag per dag per station")
                    + '</figure>')
    body.append('</section>')

    # ---- data notes + downloads
    body.append('<section class="notes card"><h2>Over deze gegevens</h2><ul>')
    body.append('<li>Bron: Campbell Scientific CampbellON. Tijden in grafieken zijn lokale tijd; '
                'gemiddelden zijn gestempeld aan het <em>einde</em> van het interval.</li>')
    body.append('<li>Kwaliteitscontrole: alleen een grove fysische grenswaardetoets; '
                'waarden buiten de grenzen zijn weggelaten. Ontbrekende metingen worden niet geïnterpoleerd.</li>')
    for sd in stations:
        qc = ", ".join(f"{ROLES[k].label['nl'].lower()}: {v}" for k, v in sd.qc_counts.items() if v)
        bits = [f"WBGT {sd.wbgt_status}"]
        if qc:
            bits.append(f"afgekeurd: {qc}")
        bits += sd.notes
        body.append(f'<li><strong>{esc(sd.cfg.name)}</strong> — ' + "; ".join(esc(b) for b in bits) + '</li>')
    body.append('</ul><p class="downloads">Download ruwe gegevens (CSV, UTC): ' + " · ".join(
        f'<a href="data/{esc(sd.cfg.key)}.csv">{esc(sd.cfg.name)}</a>' for sd in stations) + '</p></section>')
    body.append('</main><footer><p>Voorlopige, niet-gevalideerde gegevens. '
                'Gegenereerd automatisch; vernieuwt elke '
                f'{cfg.refresh_minutes} minuten.</p></footer>')

    page = (f'<!DOCTYPE html>\n<html lang="nl"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta http-equiv="refresh" content="{cfg.refresh_minutes * 60}">'
            f'<meta name="theme-color" content="{LINTBLAUW}">'
            f'<title>{esc(cfg.title)}</title><link rel="stylesheet" href="style.css"></head>'
            f'<body>{"".join(body)}<script src="dashboard.js"></script></body></html>\n')
    (out / "index.html").write_text(page, encoding="utf-8")
    return out / "index.html"


def _legend(stations, colors, kind: str) -> str:
    """Legend mirrors the mark: a line key for line charts, a swatch for columns."""
    items = []
    for sd in stations:
        c = colors[sd.cfg.key]
        mark = (f'<line x1="1" x2="17" y1="5" y2="5" stroke="{c}" stroke-width="2" stroke-linecap="round"/>'
                if kind == "line" else f'<rect x="1" y="1" width="16" height="8" rx="2" fill="{c}"/>')
        items.append(f'<li><svg width="18" height="10" aria-hidden="true">{mark}</svg>{esc(sd.cfg.name)}</li>')
    return '<ul class="legend">' + "".join(items) + '</ul>'


def _tzname(t: pd.Timestamp) -> str:
    return t.tzname() or ""


def _latest(sd: StationData, col: str):
    if col not in sd.raw:
        return None, None
    s = sd.raw[col].dropna()
    if s.empty:
        return None, None
    return float(s.iloc[-1]), s.index[-1]


def _station_card(sd: StationData, color: str, now: datetime, cfg: Config) -> str:
    last = sd.last_ts
    age_min = (pd.Timestamp(now) - last).total_seconds() / 60 if last is not None else None
    when = last.tz_convert(cfg.timezone).strftime("%d-%m %H:%M") if last is not None else "geen gegevens"
    stale = age_min is None or age_min > cfg.stale_after_minutes
    head = (f'<div class="card station"><h3><span class="key" style="background:{color}" '
            f'aria-hidden="true"></span>{esc(sd.cfg.name)}</h3>'
            f'<p class="obs{" stale" if stale else ""}">'
            + ('<span class="icon" aria-hidden="true">⚠</span> ' if stale else "")
            + f'Laatste meting {esc(when)}</p><div class="tiles">')
    tiles = []
    for key in TILE_ORDER:
        if key == "precipitation_24h":
            if "precipitation" not in sd.raw:
                continue
            s = sd.raw["precipitation"]
            s = s[s.index > pd.Timestamp(now) - pd.Timedelta(hours=24)]
            v = float(s.sum(min_count=1)) if s.notna().any() else None
            tiles.append(_tile("Neerslag 24 uur", fmt(v, 1), "mm"))
            continue
        v, _ = _latest(sd, key)
        if key not in sd.raw:
            continue
        role = ROLES[key]
        extra = ""
        if key == "wind_speed":
            g, _ = _latest(sd, "wind_gust")
            d, _ = _latest(sd, "wind_direction")
            if d is not None:
                extra += f"{COMPASS[int((d % 360) / 22.5 + 0.5) % 16]} ({fmt(d, 0)}°)"
            if g is not None:
                extra += (" · " if extra else "") + f"stoot {fmt(g, 1)} m/s"
        tiles.append(_tile(role.label["nl"], fmt(v, role.decimals), UNIT_SYMBOL[role.unit], extra))
    if "wbgt" not in sd.raw and cfg.wbgt_enabled:
        tiles.append(_tile("WBGT", "–", "°C", sd.wbgt_status))
    return head + "".join(tiles) + "</div></div>"


def _tile(label, value, unit, extra="") -> str:
    return (f'<div class="tile"><div class="label">{esc(label)}</div>'
            f'<div class="value">{esc(value)}<span class="u"> {esc(unit)}</span></div>'
            + (f'<div class="extra">{esc(extra)}</div>' if extra else "") + '</div>')
