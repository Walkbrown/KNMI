"""Physical quantities the dashboard knows about.

Each role has a canonical unit. Incoming units (as reported by CampbellON) are mapped to
the canonical unit through an explicit conversion table; an unknown unit is a hard error,
never a silent pass-through (cf. Ecowitt km/h labelled as m/s).
Plausibility limits are coarse gross-error checks for a mid-latitude lowland site, not
climatological QC.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Role:
    key: str
    unit: str                      # canonical unit
    label: dict                    # {"nl": ..., "en": ...}
    lo: float                      # plausibility limits in canonical unit
    hi: float
    agg: str = "mean"              # how to aggregate to the plot resolution: mean|sum|max|circmean
    decimals: int = 1
    chart: bool = True             # gets its own chart


def _same(x):
    return x


# accepted spellings -> converter to canonical unit. Keys are normalised with _norm().
CONVERSIONS: dict[str, dict[str, Callable]] = {
    "degC": {"degc": _same, "c": _same, "°c": _same, "deg c": _same, "celsius": _same,
             "°f": lambda f: (f - 32.0) * 5.0 / 9.0, "degf": lambda f: (f - 32.0) * 5.0 / 9.0,
             "k": lambda k: k - 273.15},
    "%": {"%": _same, "percent": _same, "%rh": _same, "% rh": _same},
    "m/s": {"m/s": _same, "m s⁻¹": _same, "km h⁻¹": lambda v: v / 3.6, "meters/second": _same, "m s-1": _same, "mps": _same,
            "km/h": lambda v: v / 3.6, "kph": lambda v: v / 3.6,
            "mph": lambda v: v * 0.44704, "knots": lambda v: v * 0.514444,
            "kn": lambda v: v * 0.514444, "kt": lambda v: v * 0.514444},
    "deg": {"deg": _same, "°": _same, "degrees": _same, "degree": _same},
    "hPa": {"hpa": _same, "mbar": _same, "mb": _same, "millibar": _same,
            "kpa": lambda p: p * 10.0, "pa": lambda p: p / 100.0,
            "inhg": lambda p: p * 33.8639, "mmhg": lambda p: p * 1.33322},
    "W/m2": {"w/m2": _same, "w m⁻²": _same, "w/m^2": _same, "w/m²": _same, "w m-2": _same,
             "watts/meter^2": _same, "w/meter^2": _same,
             "kw/m2": lambda q: q * 1000.0, "kw/m^2": lambda q: q * 1000.0},
    "mm": {"mm": _same, "cm": lambda x: x * 10.0, "millimeters": _same, "in": lambda x: x * 25.4,
           "inches": lambda x: x * 25.4},
}

ROLES: dict[str, Role] = {r.key: r for r in [
    Role("air_temperature", "degC", {"nl": "Luchttemperatuur", "en": "Air temperature"}, -40, 50),
    Role("relative_humidity", "%", {"nl": "Relatieve vochtigheid", "en": "Relative humidity"}, 0, 103, decimals=0),
    Role("dewpoint", "degC", {"nl": "Dauwpunt", "en": "Dew point"}, -50, 35),
    Role("wind_speed", "m/s", {"nl": "Windsnelheid", "en": "Wind speed"}, 0, 75),
    Role("wind_gust", "m/s", {"nl": "Windstoot", "en": "Wind gust"}, 0, 90, agg="max", chart=False),
    Role("wind_direction", "deg", {"nl": "Windrichting", "en": "Wind direction"}, 0, 360,
         agg="circmean", decimals=0, chart=False),
    Role("pressure", "hPa", {"nl": "Luchtdruk (station)", "en": "Station pressure"}, 850, 1085),
    Role("global_radiation", "W/m2", {"nl": "Globale straling", "en": "Global radiation"}, -10, 1400, decimals=0),
    Role("globe_temperature", "degC", {"nl": "Globetemperatuur", "en": "Black-globe temperature"}, -40, 80),
    Role("precipitation", "mm", {"nl": "Neerslag", "en": "Precipitation"}, 0, 60, agg="sum"),
    # derived
    Role("wbgt", "degC", {"nl": "WBGT", "en": "WBGT"}, -40, 60),
]}

UNIT_SYMBOL = {"degC": "°C", "%": "%", "m/s": "m/s", "deg": "°", "hPa": "hPa",
               "W/m2": "W/m²", "mm": "mm"}


def _norm(u: str) -> str:
    return " ".join(u.strip().lower().replace("deg ", "deg").split())


def converter(role: Role, unit: str | None, allow_missing: bool) -> tuple[Callable, str]:
    """Return (fn, note). Raises ValueError for units we cannot interpret."""
    if unit is None or unit == "":
        if allow_missing:
            return _same, f"unit not configured in CampbellON; assumed {role.unit}"
        raise ValueError(f"{role.key}: CampbellON reports no unit; set "
                         f"allow_missing_units = true only if you have checked the logger "
                         f"program writes {role.unit}")
    table = CONVERSIONS[role.unit]
    key = _norm(unit)
    if key not in table:
        raise ValueError(f"{role.key}: unit '{unit}' is not a known spelling of {role.unit}; "
                         f"add it to roles.CONVERSIONS after checking")
    fn = table[key]
    note = "" if fn is _same else f"converted from {unit} to {role.unit}"
    return fn, note
