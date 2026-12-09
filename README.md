# KNMI AWS dashboard — De Bilt & Sonnenborgh

A static dashboard for the two new Campbell AWS stations. It fetches data from the CampbellON
API, checks units, runs a gross-error QC and (optionally) WBGT, and publishes plain
HTML with inline SVG charts to GitHub Pages. It works in any browser, and needs no JavaScript to
read (a small ES5 script adds hover tooltips).

Everything runs on GitHub; there is no server of our own.

```
 GitHub Actions schedule (every 10 min, best-effort)
        │
        ▼
 CampbellON API → units/QC → WBGT → site/ → GitHub Pages
```

The build is stateless. Each run fetches the last `window_days` from CampbellON, so the
dashboard keeps no data of its own. CampbellON is the archive. 

## Status of this version

| Part | State |
|---|---|
| API client (tokens, stations, datastreams, multi-stream datapoints, truncation split, 429/5xx retry) | Written against the CampbellON OpenAPI 3.1 spec; **tested only against the local mock**, not the live API |
| Unit checks + conversion (unknown unit = hard stop) | Tested |
| QC (gross limits, RH 100–103 % clipped, no gap interpolation) | Tested |
| Plot aggregation (interval-end stamped; circular mean for direction) | Tested |
| WBGT | **Not wired.** `aws_dashboard/wbgt.py::_run` is a stub for your validated module; the page says “niet berekend” until then |
| Dashboard rendering | Checked visually at desktop and phone widths with synthetic data |
| GitHub Actions schedule + Pages deploy + monthly keepalive | Written, YAML validated, not yet run on GitHub |
| “Gegevens niet actueel” banner checked in the viewer's browser | Tested (frozen page shows it; fresh page doesn't) |

## Setup

1. **Find the API host.** The OpenAPI spec doesn't name a server. Use the host you
   sign in to CampbellON on (or ask Campbell support), e.g. `https://<host>`.
2. **Create a CampbellON service account** (client id + secret). The spec recommends this for
   unattended jobs: it survives SSO enforcement and doesn't depend on one person's login.
   A user login (`CAMPBELL_USERNAME`/`CAMPBELL_PASSWORD`) also works.
3. **GitHub repo + secrets.** Create a *public* repo and push this folder. Then:
   * Settings → Pages → Source: **GitHub Actions**.
   * Settings → Secrets and variables → Actions: add `CAMPBELL_BASE_URL`, `CAMPBELL_ORG_ID`,
     `CAMPBELL_CLIENT_ID`, `CAMPBELL_CLIENT_SECRET`.
   * If `main` has branch protection, allow `github-actions[bot]` to push, or the monthly
     keepalive commit will fail.
   * Until step 4 is done the scheduled *dashboard* runs fail with "campbell_station_id not
     set" (and GitHub emails you about it). That's expected; you can disable the workflow
     in the Actions tab until `config.toml` is filled in.
4. **Discover the stations and field names.** Actions tab → *discover* → Run workflow. The
   station ids and `Table.Field` names appear in the run summary (public in a public repo;
   no secrets). Copy them into `config.toml` and commit it in the GitHub web editor. Write a
   field as `Table.Field` if the same name exists in more than one logger table.
5. **First build.** The commit starts the *dashboard* workflow. It **stops** on any unit it
   doesn't recognise. Read the message in the run log and extend `roles.CONVERSIONS` only
   after confirming what the logger writes. Once it's green, the site is at
   `https://<user>.github.io/<repo>/` and refreshes every 10 minutes.
6. **Wire WBGT.** Edit `_run()` in `aws_dashboard/wbgt.py` to call your module. The contract
   is in the docstring: canonical units in, a `wbgt` column out. Timestamps are
   interval-end, which matters for the zenith angle of interval averages.

### Saving API quota (optional)
The response headers in the spec examples show a quota of 200 requests per hour. Check the real
`ratelimit-limit` in the build log. A run uses 3 + one per station (token, stations,
datastreams per station, data). Pin `[stations.datastream_ids]` and the station
latitude/longitude in `config.toml` to cut that to 2.

## Running on GitHub only: what to expect

* **Timing is not guaranteed.** GitHub runs scheduled workflows when it has capacity. Runs
  can be minutes to hours late, especially on new repositories, and some can be dropped
  without any error. The page compares the newest observation with the viewer's clock and
  shows *Gegevens niet actueel* after `stale_after_minutes` (60), so a stalled page
  never looks current.
* **60-day rule.** GitHub disables schedules in public repos after 60 days without
  repository activity, and workflow runs don't count. `keepalive.yml` commits a timestamp
  on the 1st of each month to prevent this. I haven't been able to verify that a bot commit
  resets GitHub's clock. If the dashboard ever stops, look in the Actions tab for a
  disabled workflow and re-enable it with one click.
* **Cost.** Standard GitHub-hosted runners are free for public repositories and Pages.
  In a *private* repo, 144 runs a day would use up the free minutes within weeks, and Pages
  needs a paid plan there anyway.
* **API budget.** 6 runs/h × 5 requests = 30 requests/h (12/h with pinned ids).

## Things to check before going live

* **Logger clock: checked.** On 2026-12-09 the newest rows arrived stamped in real UTC,
  so the loggers run on UTC.
* **Units.** CampbellON's unit labels are mostly missing and partly shifted by one row,
  so `config.toml` declares each field's unit per station; a CampbellON label that
  disagrees is listed in the page's data notes. **Wind m/s vs km/h is still to confirm.**
* **Instruments.** The logger program lists sensors that aren't installed at De Bilt (CMP3,
  30 m EE181, RainE). Those fields are left out of `config.toml`. Neither station has a
  barometer, so WBGT needs a pressure source before it can be computed.
* **Precipitation** uses the RainE 10-minute totals (`rain_mm_m2_lastcall_Tot`), not the
  running counter.
* **Public data.** GitHub Pages on a free account needs a public repo, so the site and
  the CSV downloads are public. Secrets stay in Actions secrets.
* **Branding.** The colours are the Rijkshuisstijl palette (rijkshuisstijl.nl), which KNMI
  follows. No rijkslogo is included: that, the RijksSans font and publishing a
  KNMI-branded page outside knmi.nl should go via KNMI communications.

## Running locally (optional)
Not needed for production, but useful for development:
```bash
pip install -r requirements.txt
export CAMPBELL_BASE_URL=https://<host> CAMPBELL_ORG_ID=<org-uuid>
export CAMPBELL_CLIENT_ID=... CAMPBELL_CLIENT_SECRET=...
python -m aws_dashboard discover
python -m aws_dashboard build --out site      # open site/index.html
```

## Local preview with synthetic data
```bash
python tools/mock_campbell.py 8765 &
CAMPBELL_CLIENT_ID=x CAMPBELL_CLIENT_SECRET=y \
  python -m aws_dashboard build --config tests/mock_config.toml --out /tmp/site
python -m pytest -q
```
