"""CLI.

    python -m aws_dashboard discover [--config config.toml]
    python -m aws_dashboard build    [--config config.toml] [--out site]
"""
from __future__ import annotations

import argparse
import logging
import sys

from . import config as config_mod
from .campbell import CampbellClient, CampbellError
from .pipeline import aggregate, archive, fetch, resolve
from .render import build as render
from .wbgt import add_wbgt


def _client(cfg):
    return CampbellClient(cfg.base_url, cfg.organization_id, cfg.credentials)


def cmd_discover(cfg) -> int:
    c = _client(cfg)
    for st in c.list_stations():
        m = st.get("metadata", {})
        loc = m.get("location") or {}
        print(f"\nSTATION  {m.get('name')!r}\n  id: {st['id']}\n  location: "
              f"lat={loc.get('latitude')} lon={loc.get('longitude')} elev={loc.get('elevation')}")
        streams = c.list_datastreams(st["id"])
        print(f"  {len(streams)} datastreams:")
        print(f"    {'table.field':40s} {'interval':10s} {'status':8s} id")
        for d in sorted(streams, key=lambda d: (d['metadata'].get('table', ''), d['metadata'].get('field', ''))):
            dm = d["metadata"]
            name = f"{dm.get('table', '?')}.{dm.get('field', '?')}"
            print(f"    {name:40s} {dm.get('interval', ''):10s} {dm.get('status', 'active'):8s} {d['id']}")
    print(f"\n({c.requests_made} API requests; ratelimit-remaining={c.ratelimit_remaining})")
    print("Units are only reported with data; `build` checks them and stops on an unknown unit.")
    return 0


def cmd_build(cfg, out: str) -> int:
    c = _client(cfg)
    resolve(c, cfg)
    stations = fetch(c, cfg)
    for sd in stations:
        if cfg.wbgt_enabled:
            add_wbgt(sd)
        aggregate(sd, cfg.plot_resolution)
    if cfg.archive_dir:
        archive(stations, cfg.archive_dir)
    page = render(cfg, stations, out)
    for sd in stations:
        logging.info("%s: %d rows, last=%s, wbgt=%s, qc=%s", sd.cfg.key, len(sd.raw),
                     sd.last_ts, sd.wbgt_status, {k: v for k, v in sd.qc_counts.items() if v})
    print(page)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="aws_dashboard")
    ap.add_argument("command", choices=["discover", "build"])
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--out", default="site")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = config_mod.load(a.config)
    try:
        return cmd_discover(cfg) if a.command == "discover" else cmd_build(cfg, a.out)
    except (CampbellError, ValueError) as e:
        logging.error("%s", e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
