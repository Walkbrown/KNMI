"""Fetch → tidy → unit-check → QC → (WBGT) → aggregate.

Everything is kept in UTC internally. Campbell aggregated rows are stamped at the END of
their interval (datalogger convention), so plot aggregation here does the same
(closed='right', label='right').
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .campbell import CampbellClient, CampbellError
from .config import Config, StationCfg
from .roles import ROLES, converter

log = logging.getLogger(__name__)


@dataclass
class StationData:
    cfg: StationCfg
    raw: pd.DataFrame                      # UTC index, one column per role (canonical units)
    plot: pd.DataFrame                     # aggregated to plot resolution
    plot_freq: str
    notes: list[str] = field(default_factory=list)
    qc_counts: dict[str, int] = field(default_factory=dict)
    wbgt_status: str = "not requested"

    @property
    def last_ts(self):
        return self.raw.dropna(how="all").index.max() if len(self.raw) else None


# ------------------------------------------------------------------ resolve ids
def resolve(client: CampbellClient, cfg: Config) -> None:
    """Fill station datastream ids and missing location from CampbellON (mutates cfg)."""
    pinned = all(st.latitude is not None and st.longitude is not None
                 and set(st.fields) <= set(st.datastream_ids) for st in cfg.stations)
    if pinned:
        return                                    # nothing to look up: saves API quota
    stations = {s["id"]: s for s in client.list_stations()}
    for st in cfg.stations:
        if not st.campbell_station_id:
            raise CampbellError(f"{st.key}: campbell_station_id not set; run `discover`")
        meta = stations.get(st.campbell_station_id)
        if meta is None:
            raise CampbellError(f"{st.key}: station {st.campbell_station_id} not found in "
                                f"organization (check id and that the account can see it)")
        loc = (meta.get("metadata") or {}).get("location") or {}
        st.latitude = st.latitude if st.latitude is not None else loc.get("latitude")
        st.longitude = st.longitude if st.longitude is not None else loc.get("longitude")
        st.elevation = st.elevation if st.elevation is not None else loc.get("elevation")

        todo = {r: f for r, f in st.fields.items() if r not in st.datastream_ids}
        if not todo:
            continue
        streams = client.list_datastreams(st.campbell_station_id)
        for role, spec in todo.items():
            table, _, fld = spec.rpartition(".")
            hits = [d for d in streams
                    if d["metadata"].get("field") == fld
                    and (not table or d["metadata"].get("table") == table)]
            active = [d for d in hits if d["metadata"].get("status", "active") == "active"]
            hits = active or hits
            if not hits:
                raise CampbellError(f"{st.key}.{role}: no datastream with field '{spec}' "
                                    f"on this station; run `discover` for the list")
            if len(hits) > 1:
                tables = sorted({d['metadata'].get('table') for d in hits})
                raise CampbellError(f"{st.key}.{role}: field '{fld}' exists in tables "
                                    f"{tables}; write it as 'Table.{fld}'")
            st.datastream_ids[role] = hits[0]["id"]


# ------------------------------------------------------------------ fetch
def fetch(client: CampbellClient, cfg: Config, now: datetime | None = None) -> list[StationData]:
    now = now or datetime.now(timezone.utc)
    start = now - timedelta(days=cfg.window_days)
    id_map = {}                                   # uuid -> (station_key, role)
    for st in cfg.stations:
        for role, uid in st.datastream_ids.items():
            id_map[uid] = (st.key, role)
    if not id_map:
        raise CampbellError("no datastreams configured for any station")
    body = client.datapoints(list(id_map), start, now, resolution=cfg.resolution)
    log.info("CampbellON: %d rows, resolution=%s, %d requests, ratelimit-remaining=%s",
             len(body["data"]), body["meta"].get("resolution"), client.requests_made,
             client.ratelimit_remaining)
    return [tidy(st, body, id_map, cfg) for st in cfg.stations]


def rows_to_frame(data: list[dict], ids: list[str]) -> pd.DataFrame:
    if not data:
        return pd.DataFrame(columns=ids, index=pd.DatetimeIndex([], tz="UTC", name="ts"))
    ts = pd.to_datetime([r["ts"] for r in data], utc=True)
    cols = {i: [r.get("v", {}).get(i) for r in data] for i in ids}
    df = pd.DataFrame(cols, index=ts)
    df.index.name = "ts"
    df = df.apply(pd.to_numeric, errors="coerce")       # text readings / NAN sentinels -> NaN
    # rows from several requests: one row per ts, first non-null value per column
    df = df.groupby(level=0).first().sort_index()
    return df


def _same_unit(role, a: str, b: str) -> bool:
    """True if two unit spellings convert identically (e.g. '°C' and 'degC')."""
    try:
        fa, _ = converter(role, a, False)
        fb, _ = converter(role, b, False)
    except ValueError:
        return False
    return abs(fa(7.3) - fb(7.3)) < 1e-9


def tidy(st: StationCfg, body: dict, id_map: dict, cfg: Config) -> StationData:
    ids = [uid for uid, (k, _) in id_map.items() if k == st.key]
    df = rows_to_frame(body["data"], ids)
    notes, qc = [], {}
    out = pd.DataFrame(index=df.index)
    for uid in ids:
        role = ROLES[id_map[uid][1]]
        api_unit = (body["datastreams"].get(uid) or {}).get("unit")
        unit = st.units.get(role.key) or api_unit
        if st.units.get(role.key) and api_unit and not _same_unit(role, api_unit, unit):
            notes.append(f"{role.label['nl'].lower()}: eenheidslabel '{api_unit}' in CampbellON "
                         f"genegeerd; logger schrijft {unit}")
        fn, note = converter(role, unit, cfg.allow_missing_units)
        if note:
            notes.append(f"{role.key}: {note}")
        s = fn(df[uid].astype(float))
        if role.key == "relative_humidity":
            s = s.mask((s > 100) & (s <= role.hi), 100.0)   # 100–103 % is sensor overshoot
        bad = (s < role.lo) | (s > role.hi)
        qc[role.key] = int(bad.sum())
        out[role.key] = s.mask(bad)
    out = out.dropna(how="all")
    return StationData(cfg=st, raw=out, plot=pd.DataFrame(), plot_freq=cfg.plot_resolution,
                       notes=notes, qc_counts=qc)


# ------------------------------------------------------------------ aggregate
def infer_interval(idx: pd.DatetimeIndex) -> pd.Timedelta | None:
    if len(idx) < 3:
        return None
    return pd.Series(idx).diff().dropna().median()


def aggregate(sd: StationData, requested: str) -> None:
    freq = pd.Timedelta(requested)
    native = infer_interval(sd.raw.index)
    if native is not None and native > freq:
        freq = native.ceil("min")          # never plot finer than the logger records
        sd.notes.append(f"plot resolution raised to logger interval {freq}")
    sd.plot_freq = _fmt_freq(freq)
    if sd.raw.empty:
        sd.plot = sd.raw.copy()
        return
    r = sd.raw.resample(freq, closed="right", label="right")
    cols = {}
    for c in sd.raw.columns:
        agg = ROLES[c].agg
        if agg == "sum":
            cols[c] = r[c].sum(min_count=1)
        elif agg == "max":
            cols[c] = r[c].max()
        elif agg == "circmean":
            rad = np.deg2rad(sd.raw[c])
            sn = np.sin(rad).resample(freq, closed="right", label="right").mean()
            cs = np.cos(rad).resample(freq, closed="right", label="right").mean()
            cols[c] = (np.rad2deg(np.arctan2(sn, cs)) % 360).where(sn.notna())
        else:
            cols[c] = r[c].mean()
    sd.plot = pd.DataFrame(cols)


def _fmt_freq(td: pd.Timedelta) -> str:
    m = int(td.total_seconds() // 60)
    return f"{m // 60}h" if m % 60 == 0 and m >= 60 else f"{m}min"


# ------------------------------------------------------------------ archive
def archive(stations: list[StationData], directory: str) -> None:
    """Merge raw data into monthly Parquet files (optional; local runs only, since
    GitHub-hosted runners are discarded after each job)."""
    base = Path(directory)
    for sd in stations:
        if sd.raw.empty:
            continue
        d = base / sd.cfg.key
        d.mkdir(parents=True, exist_ok=True)
        for month, part in sd.raw.groupby(sd.raw.index.strftime("%Y-%m")):
            f = d / f"{month}.parquet"
            if f.exists():
                old = pd.read_parquet(f)
                part = pd.concat([old, part])
                part = part[~part.index.duplicated(keep="last")].sort_index()
            part.to_parquet(f)
