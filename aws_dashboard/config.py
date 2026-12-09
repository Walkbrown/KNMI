"""Load config.toml; secrets and ids come from the environment, never from the file."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .campbell import Credentials
from .roles import ROLES


@dataclass
class StationCfg:
    key: str
    name: str
    campbell_station_id: str
    fields: dict[str, str]                       # role -> datastream field name ("Table.Field" allowed)
    datastream_ids: dict[str, str] = field(default_factory=dict)  # role -> uuid (optional pin)
    units: dict[str, str] = field(default_factory=dict)  # role -> unit the LOGGER writes (overrides CampbellON)
    latitude: float | None = None
    longitude: float | None = None
    elevation: float | None = None


@dataclass
class Config:
    base_url: str
    organization_id: str
    credentials: Credentials
    stations: list[StationCfg]
    window_days: float = 7
    plot_resolution: str = "10min"
    resolution: str = "raw"
    allow_missing_units: bool = False
    title: str = "KNMI automatische weerstations"
    subtitle: str = ""
    language: str = "nl"
    timezone: str = "Europe/Amsterdam"
    refresh_minutes: int = 10
    stale_after_minutes: int = 60
    wbgt_enabled: bool = True
    archive_dir: str | None = None


def load(path: str | Path) -> Config:
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    c, s, site, w = raw.get("campbell", {}), raw.get("fetch", {}), raw.get("site", {}), raw.get("wbgt", {})

    def env(key, default=None):
        v = os.environ.get(key)
        return v if v else default          # an empty Actions secret must not override the file
    stations = []
    for st in raw.get("stations", []):
        unknown = set(st.get("fields", {})) - set(ROLES)
        if unknown:
            raise ValueError(f"station {st['key']}: unknown roles {sorted(unknown)}; "
                             f"valid: {sorted(ROLES)}")
        stations.append(StationCfg(
            key=st["key"], name=st["name"],
            campbell_station_id=env(f"CAMPBELL_STATION_{st['key'].upper()}",
                                    st.get("campbell_station_id", "")),
            fields={k: v for k, v in st.get("fields", {}).items() if v},
            datastream_ids={k: v for k, v in st.get("datastream_ids", {}).items() if v},
            units={k: v for k, v in st.get("units", {}).items() if v},
            latitude=st.get("latitude"), longitude=st.get("longitude"),
            elevation=st.get("elevation")))
    if not stations:
        raise ValueError("config has no [[stations]]")
    return Config(
        base_url=env("CAMPBELL_BASE_URL", c.get("base_url", "")),
        organization_id=env("CAMPBELL_ORG_ID", c.get("organization_id", "")),
        credentials=Credentials(client_id=env("CAMPBELL_CLIENT_ID"),
                                client_secret=env("CAMPBELL_CLIENT_SECRET"),
                                username=env("CAMPBELL_USERNAME"),
                                password=env("CAMPBELL_PASSWORD")),
        stations=stations,
        window_days=float(s.get("window_days", 7)),
        plot_resolution=s.get("plot_resolution", "10min"),
        resolution=s.get("resolution", "raw"),
        allow_missing_units=bool(s.get("allow_missing_units", False)),
        title=site.get("title", Config.title),
        subtitle=site.get("subtitle", ""),
        language=site.get("language", "nl"),
        timezone=site.get("timezone", "Europe/Amsterdam"),
        refresh_minutes=int(site.get("refresh_minutes", 10)),
        stale_after_minutes=int(site.get("stale_after_minutes", 60)),
        wbgt_enabled=bool(w.get("enabled", True)),
        archive_dir=env("AWS_ARCHIVE_DIR", s.get("archive_dir") or None),
    )
