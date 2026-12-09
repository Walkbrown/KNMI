"""WBGT stage: a thin adapter around an external, validated WBGT implementation.

The dashboard deliberately does not contain its own WBGT physics. Point it at your
validated module (e.g. meteoa_wbgt, Liljegren et al. 2008) by editing `_run` below; the
rest of the pipeline only relies on the contract:

    _run(df, lat, lon, elevation) -> DataFrame indexed like df with at least column "wbgt"
                                      (degC); optional extra columns are ignored.

`df` holds QC'd raw observations in canonical units, UTC index:
air_temperature [degC], relative_humidity [%], wind_speed [m/s], pressure [hPa],
and globe_temperature [degC] and/or global_radiation [W/m2].
Timestamps are interval-END (Campbell convention) — relevant for the solar zenith
angle of interval averages.
"""
from __future__ import annotations

import logging

import pandas as pd

from .pipeline import StationData

log = logging.getLogger(__name__)

REQUIRED = ["air_temperature", "relative_humidity", "wind_speed", "pressure"]
RADIATION = ["globe_temperature", "global_radiation"]


class AdapterNotWired(RuntimeError):
    pass


def _run(df: pd.DataFrame, lat: float, lon: float, elevation: float) -> pd.DataFrame:
    # Example wiring (replace with the real call and argument names of your module):
    #
    #     import meteoa_wbgt
    #     res = meteoa_wbgt.<function>(ta=df.air_temperature, rh=df.relative_humidity, ...)
    #     return pd.DataFrame({"wbgt": res.wbgt}, index=df.index)
    raise AdapterNotWired("WBGT adapter not wired: edit aws_dashboard/wbgt.py::_run")


def add_wbgt(sd: StationData) -> None:
    have = set(sd.raw.columns)
    from .roles import ROLES
    missing = [ROLES[c].label["nl"].lower() for c in REQUIRED if c not in have]
    if not any(c in have for c in RADIATION):
        missing.append("globetemperatuur of globale straling")
    if missing:
        sd.wbgt_status = "niet berekend: ontbrekende invoer " + ", ".join(missing)
        return
    if None in (sd.cfg.latitude, sd.cfg.longitude):
        sd.wbgt_status = "niet berekend: stationslocatie onbekend"
        return
    try:
        res = _run(sd.raw, sd.cfg.latitude, sd.cfg.longitude, sd.cfg.elevation or 0.0)
    except AdapterNotWired as e:
        sd.wbgt_status = "niet berekend: WBGT-module nog niet gekoppeld"
        log.warning("%s: %s", sd.cfg.key, e)
        return
    except Exception as e:                       # never let WBGT take the dashboard down
        sd.wbgt_status = f"fout in WBGT-berekening ({type(e).__name__})"
        log.exception("%s: WBGT failed", sd.cfg.key)
        return
    if "wbgt" not in res:
        sd.wbgt_status = "fout: WBGT-module gaf geen kolom 'wbgt'"
        return
    sd.raw["wbgt"] = res["wbgt"].reindex(sd.raw.index).astype(float)
    basis = "globetemperatuur" if "globe_temperature" in have else "globale straling (gemodelleerde globe)"
    sd.wbgt_status = f"berekend uit {basis}"
