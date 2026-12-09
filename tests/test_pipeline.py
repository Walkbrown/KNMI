import socket
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from aws_dashboard import campbell, config, pipeline, render          # noqa: E402
from aws_dashboard.roles import ROLES, converter                       # noqa: E402
import mock_campbell                                                   # noqa: E402


# ---------------------------------------------------------------- units
@pytest.mark.parametrize("unit,val,expect", [
    ("°C", 10, 10), ("deg C", 10, 10), ("°F", 50, 10), ("K", 283.15, 10)])
def test_temperature_units(unit, val, expect):
    fn, _ = converter(ROLES["air_temperature"], unit, False)
    assert fn(val) == pytest.approx(expect)


def test_kmh_is_converted_not_passed_through():
    fn, note = converter(ROLES["wind_speed"], "km/h", False)
    assert fn(36.0) == pytest.approx(10.0)
    assert "converted" in note


def test_mbar_equals_hpa_and_kpa_converts():
    assert converter(ROLES["pressure"], "mbar", False)[0](1013.0) == 1013.0
    assert converter(ROLES["pressure"], "kPa", False)[0](101.3) == pytest.approx(1013.0)


def test_unknown_unit_is_an_error():
    with pytest.raises(ValueError, match="not a known spelling"):
        converter(ROLES["wind_speed"], "furlongs/fortnight", False)


def test_missing_unit_needs_explicit_opt_in():
    with pytest.raises(ValueError):
        converter(ROLES["air_temperature"], None, False)
    fn, note = converter(ROLES["air_temperature"], None, True)
    assert "assumed" in note


# ---------------------------------------------------------------- frames + QC
def test_rows_to_frame_merges_chunks_and_coerces_text():
    rows = [{"ts": "2026-11-26T10:00:00Z", "v": {"a": 1.0, "b": None}},
            {"ts": "2026-11-26T10:00:00Z", "v": {"b": 2.0}},          # same ts from 2nd chunk
            {"ts": "2026-11-26T10:01:00Z", "v": {"a": "No card present", "b": 3}}]
    df = pipeline.rows_to_frame(rows, ["a", "b"])
    assert len(df) == 2
    assert df.loc["2026-11-26T10:00:00Z", "b"] == 2.0
    assert np.isnan(df.loc["2026-11-26T10:01:00Z", "a"])
    assert str(df.index.tz) == "UTC"


def _cfg_one_station():
    st = config.StationCfg("x", "X", "sid", {"relative_humidity": "RH", "air_temperature": "T"})
    return config.Config("http://h", "org", campbell.Credentials(), [st]), st


def test_rh_overshoot_clipped_gross_errors_removed_nan_preserved():
    cfg, st = _cfg_one_station()
    body = {"datastreams": {"rh": {"unit": "%"}, "t": {"unit": "°C"}},
            "data": [{"ts": f"2026-11-26T10:0{i}:00Z", "v": {"rh": v, "t": 5.0}}
                     for i, v in enumerate([101.5, 104.0, None, 55.0])]}
    sd = pipeline.tidy(st, body, {"rh": ("x", "relative_humidity"), "t": ("x", "air_temperature")}, cfg)
    rh = sd.raw["relative_humidity"].to_numpy()
    assert rh[0] == 100.0                 # overshoot clipped
    assert np.isnan(rh[1])                # gross error removed
    assert np.isnan(rh[2])                # missing stays missing (not filled with 100)
    assert rh[3] == 55.0
    assert sd.qc_counts["relative_humidity"] == 1


def test_aggregation_is_end_stamped_and_wind_direction_circular():
    cfg, st = _cfg_one_station()
    idx = pd.date_range("2026-11-26T10:01Z", periods=10, freq="1min")
    raw = pd.DataFrame({"air_temperature": np.arange(10.0),
                        "wind_direction": [350.0, 10.0] * 5}, index=idx)
    sd = pipeline.StationData(cfg=st, raw=raw, plot=pd.DataFrame(), plot_freq="10min")
    pipeline.aggregate(sd, "10min")
    assert list(sd.plot.index) == [pd.Timestamp("2026-11-26T10:10Z")]   # 10:01..10:10 -> stamped 10:10
    assert sd.plot["air_temperature"].iloc[0] == pytest.approx(4.5)
    d = sd.plot["wind_direction"].iloc[0]
    assert min(d, 360 - d) < 1e-6                                       # mean of 350/10 is 0, not 180


def test_plot_resolution_never_finer_than_logger():
    cfg, st = _cfg_one_station()
    idx = pd.date_range("2026-11-26T00:30Z", periods=20, freq="30min")
    sd = pipeline.StationData(cfg=st, raw=pd.DataFrame({"air_temperature": 1.0}, index=idx),
                              plot=pd.DataFrame(), plot_freq="10min")
    pipeline.aggregate(sd, "10min")
    assert sd.plot_freq == "30min"
    assert sd.plot["air_temperature"].notna().all()


# ---------------------------------------------------------------- end to end on the mock API
@pytest.fixture(scope="module")
def mock_url():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = mock_campbell.serve(port)
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


def _mock_cfg(url, monkeypatch):
    monkeypatch.setenv("CAMPBELL_BASE_URL", url)
    monkeypatch.setenv("CAMPBELL_CLIENT_ID", "sa-test")
    monkeypatch.setenv("CAMPBELL_CLIENT_SECRET", "secret")
    return config.load(ROOT / "tests" / "mock_config.toml")


def test_truncated_responses_are_split_not_lost(mock_url, monkeypatch):
    cfg = _mock_cfg(mock_url, monkeypatch)
    monkeypatch.setattr(campbell, "MAX_POINTS_PER_DATASTREAM", 1500)
    c = campbell.CampbellClient(cfg.base_url, cfg.organization_id, cfg.credentials)
    end = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
    body = c.datapoints([next(iter(mock_campbell.DATASTREAMS))], end - timedelta(days=2), end)
    ts = pd.to_datetime([r["ts"] for r in body["data"]]).unique()
    assert len(ts) == 2 * 24 * 60                        # every minute, despite the 1500 cap


def test_unknown_field_is_reported(mock_url, monkeypatch):
    cfg = _mock_cfg(mock_url, monkeypatch)
    cfg.stations[0].fields = {"air_temperature": "NoSuchField"}
    c = campbell.CampbellClient(cfg.base_url, cfg.organization_id, cfg.credentials)
    with pytest.raises(campbell.CampbellError, match="no datastream"):
        pipeline.resolve(c, cfg)


def test_build_end_to_end(mock_url, monkeypatch, tmp_path):
    from aws_dashboard.__main__ import main
    _mock_cfg(mock_url, monkeypatch)
    rc = main(["build", "--config", str(ROOT / "tests" / "mock_config.toml"), "--out", str(tmp_path)])
    assert rc == 0
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    for chart in ("c-air_temperature", "c-relative_humidity", "c-wind_speed", "c-pressure",
                  "c-global_radiation", "c-precip"):
        assert f'id="{chart}"' in page
    assert "WBGT-module nog niet gekoppeld" in page          # honest about the missing stage
    assert "afgekeurd: luchttemperatuur" in page              # injected spikes were caught
    csv = pd.read_csv(tmp_path / "data" / "debilt.csv")
    assert csv["air_temperature [degC]"].max() < 50
    assert (tmp_path / ".nojekyll").exists()
    assert 'id="stale-client"' in page and 'data-last="' in page   # browser-side staleness check


def test_missing_credentials_message(monkeypatch):
    with pytest.raises(campbell.CampbellError, match="No Campbell credentials"):
        campbell.Credentials().token_body()


def test_config_unit_overrides_wrong_campbell_label():
    cfg, st = _cfg_one_station()
    st.fields = {"air_temperature": "T"}
    st.units = {"air_temperature": "degC"}
    body = {"datastreams": {"t": {"unit": "km h⁻¹"}},          # wrong label, as seen live
            "data": [{"ts": "2026-12-09T08:50:00Z", "v": {"t": 10.3}}]}
    sd = pipeline.tidy(st, body, {"t": ("x", "air_temperature")}, cfg)
    assert sd.raw["air_temperature"].iloc[0] == 10.3
    assert any("genegeerd" in n for n in sd.notes)
    st.units = {"air_temperature": "degC"}
    body["datastreams"]["t"]["unit"] = "°C"                     # same unit, other spelling
    assert not pipeline.tidy(st, body, {"t": ("x", "air_temperature")}, cfg).notes


def test_live_config_parses_and_maps_debilt():
    c = config.load(ROOT / "config.toml")
    deb = c.stations[0]
    assert deb.campbell_station_id == "eff9f5ab-c235-4c85-9894-6d3e0f8f87ad"
    assert set(deb.units) >= set(deb.fields)        # every configured field has a unit
    assert "global_radiation" not in deb.fields      # broken CMP3 deliberately left out


class _FakeClient:
    """Returns datastreams named exactly as on the live loggers (2026-12-09)."""
    def list_stations(self):
        return [{"id": "S1", "metadata": {"location": {"latitude": 52.1, "longitude": 5.18}}}]

    def list_datastreams(self, station_id):
        names = ["Wind_1min.Wind_speed_WVc(1)", "Wind_10min.Wind_speed_WVc(1)",
                 "Analog_Sensors_1min.EE181_3m_Temp_Avg", "Analog_Sensors_10min.EE181_3m_Temp_Avg"]
        return [{"id": f"id{i}", "metadata": {"table": n.split(".")[0], "field": n.split(".", 1)[1]}}
                for i, n in enumerate(names)]


def test_resolve_live_field_names_with_brackets_and_tables():
    st = config.StationCfg("x", "X", "S1", {"wind_speed": "Wind_1min.Wind_speed_WVc(1)",
                                            "air_temperature": "Analog_Sensors_1min.EE181_3m_Temp_Avg"})
    cfg = config.Config("http://h", "org", campbell.Credentials(), [st])
    pipeline.resolve(_FakeClient(), cfg)
    assert st.datastream_ids == {"wind_speed": "id0", "air_temperature": "id2"}


def test_same_field_in_two_tables_needs_table_prefix():
    st = config.StationCfg("x", "X", "S1", {"wind_speed": "Wind_speed_WVc(1)"})
    cfg = config.Config("http://h", "org", campbell.Credentials(), [st])
    with pytest.raises(campbell.CampbellError, match="Table"):
        pipeline.resolve(_FakeClient(), cfg)


def test_mixed_1min_and_10min_tables_keep_1min_plot_and_sum_rain():
    cfg, st = _cfg_one_station()
    idx = pd.date_range("2026-12-09T08:01Z", periods=30, freq="1min")
    raw = pd.DataFrame({"air_temperature": 10.0, "precipitation": np.nan}, index=idx)
    raw.loc[raw.index.minute % 10 == 0, "precipitation"] = 0.1      # 10-min table rows
    sd = pipeline.StationData(cfg=st, raw=raw, plot=pd.DataFrame(), plot_freq="10min")
    pipeline.aggregate(sd, "10min")
    assert sd.plot_freq == "10min"
    assert sd.plot["precipitation"].tolist() == pytest.approx([0.1, 0.1, 0.1])
