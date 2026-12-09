"""Local stand-in for CampbellON, returning responses shaped like the OpenAPI spec.

SYNTHETIC DATA ONLY - for testing the pipeline and previewing the layout.
    python tools/mock_campbell.py 8765
"""
from __future__ import annotations

import json
import math
import random
import sys
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ORG = "00000000-0000-0000-0000-00000000000a"
STATIONS = {
    "11111111-1111-1111-1111-111111111111": ("De Bilt (mock)", 52.10, 5.18, 2.0),
    "22222222-2222-2222-2222-222222222222": ("Sonnenborgh (mock)", 52.086, 5.127, 5.0),
}
FIELDS = [("AirTC_Avg", "°C"), ("RH", "%"), ("WS_ms_Avg", "m/s"), ("WS_ms_Max", "m/s"),
          ("WindDir", "deg"), ("BP_mbar_Avg", "mbar"), ("SlrW_Avg", "W/m²"),
          ("BlackGlobe_C_Avg", "°C"), ("Rain_mm_Tot", "mm")]
# Live names and (unreliable) labels as seen on the real loggers, 2026-12-09:
# (table, field, label, synthetic quantity)
LIVE = [("Analog_Sensors_1min", "EE181_3m_Temp_Avg", None, "AirTC_Avg"),
        ("Analog_Sensors_1min", "EE181_3m_RH_Avg", "%", "RH"),
        ("Analog_Sensors_1min", "BlackGlobe_Temp_Avg", "°C", "BlackGlobe_C_Avg"),
        ("Analog_Sensors_1min", "CMP3_Wm2_Avg", "W m⁻²", "SlrW_Avg"),
        ("Wind_1min", "Wind_speed_WVc(1)", None, "WS_ms_Avg"),
        ("Wind_1min", "Wind_speed_WVc(2)", None, "WindDir"),
        ("Wind_1min", "Wind_speed_3s_Max", "km h⁻¹", "WS_ms_Max"),
        ("RainE_10min_data", "rain_mm_m2_lastcall_Tot", None, "Rain_mm_Tot")]
import os
MODE_LIVE = os.environ.get("MOCK_LIVE_NAMES") == "1"


def ds_id(st: str, i: int) -> str:
    return st[:-4] + f"{i:04d}"


if MODE_LIVE:
    STATIONS = {"eff9f5ab-c235-4c85-9894-6d3e0f8f87ad": ("De Bilt 261", 52.10, 5.18, 2.0),
                "72b3d2ac-d5de-4813-a51f-175b645a148b": ("Sonnenborgh Observatory", 52.086, 5.127, 5.0)}
    DATASTREAMS = {}
    for st in STATIONS:
        for i, (tbl, fld, lab, q) in enumerate(LIVE):
            DATASTREAMS[st[:-4] + f"{i:04d}"] = (st, q, lab, tbl, fld)
else:
    DATASTREAMS = {ds_id(st, i): (st, f, u, "MetData", f) for st in STATIONS for i, (f, u) in enumerate(FIELDS)}


def synth(st: str, field: str, t: datetime) -> float | None:
    rnd = random.Random(hash((st, field, int(t.timestamp()))))
    urban = 1.2 if st.startswith(("2", "7")) else 0.0
    h = (t.hour + t.minute / 60 + 1) % 24          # ~local solar-ish hour
    day = t.timetuple().tm_yday
    diurnal = math.sin((h - 9) / 24 * 2 * math.pi)
    sun = max(0.0, math.sin((h - 8) / 9 * math.pi)) if 8 <= h <= 17 else 0.0
    cloud = 0.5 + 0.5 * math.sin(t.timestamp() / 86400 * 1.7 + (0.4 if urban else 0))
    if st.startswith("2") and datetime(t.year, t.month, t.day, tzinfo=timezone.utc) == \
            (datetime.now(timezone.utc) - timedelta(days=3)).replace(hour=0, minute=0, second=0, microsecond=0) \
            and 10 <= t.hour < 16:
        return None                                   # simulated outage
    ta = 6 + 4 * diurnal + urban + 2 * math.sin(day / 3) + rnd.gauss(0, .15)
    if field == "AirTC_Avg":
        if st.startswith("1") and t.minute == 17 and t.hour == 3 and t.day % 2 == 0:
            return 99.0                               # spike for QC to catch
        return ta
    if field == "RH":
        return min(100.5, 82 - 15 * diurnal + rnd.gauss(0, 1))
    if field == "WS_ms_Avg":
        return max(0.0, (3.2 - urban) + 1.5 * diurnal + rnd.gauss(0, .6))
    if field == "WS_ms_Max":
        return max(0.0, (5.5 - urban) + 2.5 * diurnal + abs(rnd.gauss(0, 1.2)))
    if field == "WindDir":
        return (230 + 25 * math.sin(t.timestamp() / 40000) + rnd.gauss(0, 15)) % 360
    if field == "BP_mbar_Avg":
        return 1012 + 8 * math.sin(t.timestamp() / 86400 / 2.3) - 0.12 * (5 if st.startswith("2") else 2)
    if field == "SlrW_Avg":
        return max(0.0, 380 * sun * (0.35 + 0.65 * cloud) + rnd.gauss(0, 5) * (sun > 0))
    if field == "BlackGlobe_C_Avg":
        return ta + 0.018 * 380 * sun * (0.35 + 0.65 * cloud) + rnd.gauss(0, .2)
    if field == "Rain_mm_Tot":
        wet = math.sin(t.timestamp() / 86400 * 2.1) > 0.75
        return round(rnd.choice([0, 0, 0, 0.2]) if wet else 0.0, 1)
    return None


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("ratelimit-limit", "200")
        self.send_header("ratelimit-remaining", "180")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        if self.path == "/api/v1/tokens":
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if body.get("grant_type") not in ("client_credentials", "password"):
                return self._send(400, {"error": "invalid_parameter", "message": "grant_type"})
            return self._send(200, {"access_token": "mock-token", "expires_in": 3600,
                                    "refresh_token": "r", "refresh_expires_in": 1800,
                                    "token_type": "Bearer"})
        self._send(404, {"error": "not_found", "message": self.path})

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if self.headers.get("Authorization") != "Bearer mock-token":
            return self._send(401, {"error": "unauthorized", "message": "token"})
        if u.path == f"/api/v1/organizations/{ORG}/stations":
            items = [{"id": sid, "profile": "STATION", "metadata": {
                "$profile": "station", "name": n,
                "location": {"latitude": la, "longitude": lo, "elevation": el}}}
                for sid, (n, la, lo, el) in STATIONS.items()]
            off = int(q.get("offset", 0))
            return self._send(200, items[off:off + int(q.get("limit", 100))])
        if u.path == f"/api/v1/organizations/{ORG}/datastreams":
            items = [{"id": did, "created_by": ORG, "created_ts": 0, "metadata": {
                "$profile": "datastream", "field": fld, "table": tbl,
                "status": "active", "station_id": [st]}}
                for did, (st, f, u_, tbl, fld) in DATASTREAMS.items() if st == q.get("stationId", st)]
            off = int(q.get("offset", 0))
            return self._send(200, items[off:off + int(q.get("limit", 100))])
        if u.path == f"/api/v1/data/organizations/{ORG}/datapoints":
            ids = q["datastream_ids"].split(",")
            if len(ids) > 50:
                return self._send(400, {"error": "invalid_parameter", "message": "max 50"})
            start = datetime.fromisoformat(q["start"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(q["end"].replace("Z", "+00:00"))
            limit = int(q.get("limit", 10000))
            t = start.replace(second=0, microsecond=0) + timedelta(minutes=1)
            rows = []
            while t <= end:
                v = {}
                for i in ids:
                    st_, qty, _, tbl, _ = DATASTREAMS[i]
                    if tbl.startswith("RainE_10min") and t.minute % 10:
                        continue                                  # 10-min table
                    v[i] = synth(st_, qty, t)
                rows.append({"ts": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "v": v})
                t += timedelta(minutes=1)
            trunc = len(rows) > limit
            rows = rows[:limit]
            return self._send(200, {
                "meta": {"resolution": "raw", "start": q["start"], "end": q["end"],
                         "datastream_ids": ids, "point_count": len(rows), "truncated": trunc},
                "datastreams": {i: {"field_name": DATASTREAMS[i][4], "table_name": DATASTREAMS[i][3],
                                    "unit": DATASTREAMS[i][2]} for i in ids},
                "data": rows})
        self._send(404, {"error": "not_found", "message": u.path})


def serve(port: int) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"mock CampbellON on http://127.0.0.1:{port}  org={ORG}")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
