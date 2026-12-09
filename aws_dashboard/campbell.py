"""Minimal client for the CampbellON REST API (OpenAPI 3.1, "CampbellON API Reference" v1.0.0).

Only the endpoints the dashboard needs are wrapped:

* POST /api/v1/tokens                                   -> bearer token
* GET  /api/v1/organizations/{org}/stations             -> station list (+ location)
* GET  /api/v1/organizations/{org}/datastreams          -> datastreams (field, table, interval)
* GET  /api/v1/data/organizations/{org}/datapoints      -> time-aligned rows, <= 50 datastreams/request

The spec does not name a server, so the base URL must be configured.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import requests

log = logging.getLogger(__name__)

MAX_DATASTREAMS_PER_REQUEST = 50   # spec: "Maximum 50 datastreams per request"
MAX_POINTS_PER_DATASTREAM = 50000  # spec: limit max 50,000 (default 10,000)


class CampbellError(RuntimeError):
    pass


@dataclass
class Credentials:
    """Either a service account (preferred for unattended jobs) or a user login.

    The spec recommends ``client_credentials`` for unattended use: it survives SSO
    enforcement and the departure of the person who set it up.
    """
    client_id: str | None = None
    client_secret: str | None = None
    username: str | None = None
    password: str | None = None

    def token_body(self) -> dict:
        if self.client_id and self.client_secret:
            return {"grant_type": "client_credentials",
                    "client_id": self.client_id,
                    "client_secret": self.client_secret}
        if self.username and self.password:
            # client_id is required by the schema but ignored by the server on this grant
            return {"grant_type": "password", "client_id": "cloud",
                    "username": self.username, "password": self.password}
        raise CampbellError("No Campbell credentials: set CAMPBELL_CLIENT_ID + "
                            "CAMPBELL_CLIENT_SECRET (service account) or "
                            "CAMPBELL_USERNAME + CAMPBELL_PASSWORD.")


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("naive datetime passed to Campbell client; use UTC-aware datetimes")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class CampbellClient:
    def __init__(self, base_url: str, organization_id: str, credentials: Credentials,
                 session: requests.Session | None = None, timeout: float = 60.0,
                 max_retries: int = 3):
        if not base_url or "REPLACE" in base_url:
            raise CampbellError("Campbell base URL is not configured (config.toml [campbell] "
                                "base_url or env CAMPBELL_BASE_URL).")
        if not organization_id:
            raise CampbellError("Campbell organization id is not configured "
                                "(env CAMPBELL_ORG_ID).")
        self.base_url = base_url.rstrip("/")
        self.org = organization_id
        self.creds = credentials
        self.s = session or requests.Session()
        self.timeout = timeout
        self.max_retries = max_retries
        self._token: str | None = None
        self._token_expiry = 0.0
        self.requests_made = 0
        self.ratelimit_remaining: int | None = None

    # ---------------------------------------------------------------- auth
    def _ensure_token(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        r = self.s.post(f"{self.base_url}/api/v1/tokens", json=self.creds.token_body(),
                        timeout=self.timeout)
        self.requests_made += 1
        if r.status_code != 200:
            # never echo the request body: it contains the secret
            raise CampbellError(f"Token request failed: HTTP {r.status_code} {_err(r)}")
        body = r.json()
        self._token = body["access_token"]
        self._token_expiry = time.time() + float(body.get("expires_in", 3600))
        return self._token

    # ---------------------------------------------------------------- http
    def _get(self, path: str, params: dict | None = None):
        url = f"{self.base_url}{path}"
        for attempt in range(1, self.max_retries + 1):
            r = self.s.get(url, params=params, timeout=self.timeout,
                           headers={"Authorization": f"Bearer {self._ensure_token()}"})
            self.requests_made += 1
            rem = r.headers.get("ratelimit-remaining")
            if rem is not None:
                try:
                    self.ratelimit_remaining = int(rem)
                except ValueError:
                    pass
            if r.status_code == 200:
                return r.json()
            if r.status_code == 401 and attempt == 1:
                self._token = None          # token expired mid-run: get a new one once
                continue
            if r.status_code == 429 or r.status_code >= 500:
                wait = _retry_wait(r, attempt)
                log.warning("Campbell %s on %s, retry %d/%d in %.0fs", r.status_code, path,
                            attempt, self.max_retries, wait)
                time.sleep(wait)
                continue
            raise CampbellError(f"GET {path} failed: HTTP {r.status_code} {_err(r)}")
        raise CampbellError(f"GET {path} failed after {self.max_retries} attempts")

    def _paged(self, path: str, params: dict | None = None, page: int = 1000) -> list:
        out, offset = [], 0
        while True:
            p = dict(params or {}, limit=page, offset=offset)
            batch = self._get(path, p)
            out.extend(batch)
            if len(batch) < page:
                return out
            offset += page

    # ---------------------------------------------------------------- entities
    def list_stations(self) -> list[dict]:
        return self._paged(f"/api/v1/organizations/{self.org}/stations",
                           {"exclude_versions": "true"})

    def list_datastreams(self, station_id: str | None = None) -> list[dict]:
        params = {"stationId": station_id} if station_id else {}
        return self._paged(f"/api/v1/organizations/{self.org}/datastreams", params)

    # ---------------------------------------------------------------- data
    def datapoints(self, datastream_ids: list[str], start: datetime, end: datetime,
                   resolution: str = "raw") -> dict:
        """Time-aligned rows for up to 50 datastreams.

        Returns ``{"meta":…, "datastreams": {id: {field_name, table_name, unit}}, "data": [{ts, v}]}``
        merged over as many requests as needed. If the server reports ``truncated`` the
        window is split in half and re-requested, so the result is never silently capped.
        """
        if not datastream_ids:
            raise ValueError("no datastream ids")
        merged = {"datastreams": {}, "data": [], "meta": {"resolution": None}}
        for i in range(0, len(datastream_ids), MAX_DATASTREAMS_PER_REQUEST):
            chunk = datastream_ids[i:i + MAX_DATASTREAMS_PER_REQUEST]
            part = self._datapoints_window(chunk, start, end, resolution)
            merged["datastreams"].update(part["datastreams"])
            merged["meta"]["resolution"] = part["meta"].get("resolution")
            merged["data"].extend(part["data"])   # rows for different chunks merged later by ts
        return merged

    def _datapoints_window(self, ids, start, end, resolution, depth=0):
        body = self._get(f"/api/v1/data/organizations/{self.org}/datapoints", {
            "datastream_ids": ",".join(ids), "start": _iso(start), "end": _iso(end),
            "resolution": resolution, "limit": MAX_POINTS_PER_DATASTREAM,
        })
        if body.get("meta", {}).get("truncated"):
            if depth >= 8 or (end - start).total_seconds() < 120:
                raise CampbellError("datapoints still truncated after splitting the window")
            mid = start + (end - start) / 2
            a = self._datapoints_window(ids, start, mid, resolution, depth + 1)
            b = self._datapoints_window(ids, mid, end, resolution, depth + 1)
            a["data"].extend(b["data"])
            a["datastreams"].update(b["datastreams"])
            return a
        body.setdefault("datastreams", {})
        body.setdefault("data", [])
        return body


def _err(r: requests.Response) -> str:
    try:
        j = r.json()
        return f"{j.get('error', '')}: {j.get('message', '')}".strip(": ")
    except ValueError:
        return r.text[:200]


def _retry_wait(r: requests.Response, attempt: int) -> float:
    reset = r.headers.get("ratelimit-reset") or r.headers.get("retry-after")
    try:
        return min(float(reset), 120.0)
    except (TypeError, ValueError):
        return min(5.0 * 2 ** (attempt - 1), 60.0)
