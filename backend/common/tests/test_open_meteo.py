"""Open-Meteo fallback + forecast: endpoint split, parameters, aggregation, gap-fill rules. No network."""
from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from data_acquisition import open_meteo as om

TODAY = date(2026, 11, 27)


def _payload(days: list[date], *, archive: bool):
    daily = {"time": [d.isoformat() for d in days], "temperature_2m_max": [32.0] * len(days),
             "temperature_2m_min": [22.0] * len(days), "precipitation_sum": [70.0] + [0.0] * (len(days) - 1),
             "et0_fao_evapotranspiration": [5.0] * len(days), "shortwave_radiation_sum": [20.0] * len(days)}
    if not archive:
        daily["precipitation_probability_max"] = [80] * len(days)
    hours, rh, vpd = [], [], []
    for d in days:
        for h in range(24):
            hours.append(f"{d.isoformat()}T{h:02d}:00")
            rh.append(95 if h < 6 else 60)
            vpd.append(1.0)
    hourly = {"time": hours, "relative_humidity_2m": rh, "vapour_pressure_deficit": vpd,
              "temperature_2m": [27.0] * len(hours), "wind_speed_10m": [7.2] * len(hours)}
    if archive:
        hourly["soil_moisture_0_to_7cm"] = [0.3] * len(hours)
    else:
        hourly.update({"soil_moisture_0_to_1cm": [0.1] * len(hours), "soil_moisture_1_to_3cm": [0.2] * len(hours),
                       "soil_moisture_3_to_9cm": [0.4] * len(hours)})
    return {"daily": daily, "hourly": hourly}


class _Session:
    def __init__(self, refuse_first=False):
        self.calls, self.refuse_first = [], refuse_first

    def get(self, url, params, timeout):
        self.calls.append((url, dict(params)))
        if self.refuse_first and len(self.calls) == 1:
            return SimpleNamespace(status_code=400, text="Cannot initialize WeatherVariable", json=lambda: {})
        if "archive" in url:
            s, e = date.fromisoformat(params["start_date"]), date.fromisoformat(params["end_date"])
            days = [s + timedelta(days=i) for i in range((e - s).days + 1)]
            body = _payload(days, archive=True)
        else:
            s = TODAY - timedelta(days=params["past_days"])
            days = [s + timedelta(days=i) for i in range(params["past_days"] + params["forecast_days"])]
            body = _payload(days, archive=False)
        return SimpleNamespace(status_code=200, text="", json=lambda: body)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    om._memo.clear()


def test_archive_for_old_days_forecast_for_recent_and_future():
    s = _Session()
    rows = om.daily_weather(19.27, 75.64, TODAY - timedelta(days=20), TODAY + timedelta(days=3), today=TODAY, session=s)
    urls = [c[0] for c in s.calls]
    assert urls == [om.ARCHIVE_URL, om.FORECAST_URL]
    arch, fc = s.calls[0][1], s.calls[1][1]
    for p in (arch, fc):
        assert p["timezone"] == "auto" and p["wind_speed_unit"] == "kmh" and "daily" in p and "hourly" in p
    assert arch["start_date"] == (TODAY - timedelta(days=20)).isoformat()
    assert arch["end_date"] == (TODAY - timedelta(days=om.ARCHIVE_LAG_DAYS + 1)).isoformat()
    assert "precipitation_probability_max" not in arch["daily"] and "precipitation_probability" in fc["hourly"]
    assert fc["forecast_days"] <= om.MAX_FORECAST_DAYS and fc["past_days"] >= om.ARCHIVE_LAG_DAYS
    assert len(rows) == 24 and min(rows) == TODAY - timedelta(days=20) and max(rows) == TODAY + timedelta(days=3)
    old = rows[TODAY - timedelta(days=20)]
    assert old["source"] == "open_meteo_archive" and old["forecast"] is False
    assert rows[TODAY + timedelta(days=1)]["forecast"] is True and rows[TODAY]["forecast"] is False


def test_hourly_values_become_daily_agronomy_fields():
    rows = om.daily_weather(19.27, 75.64, TODAY - timedelta(days=30), TODAY - timedelta(days=29), today=TODAY,
                            session=_Session())
    r = rows[TODAY - timedelta(days=30)]
    assert r["humid_hours"] == 6 and r["rh_max"] == 95 and r["rh_mean"] == pytest.approx((6 * 95 + 18 * 60) / 24)
    assert r["vpd"] == 1.0 and r["soil_moisture"] == pytest.approx(0.3) and r["tmean"] == 27.0 and r["wind_mean"] == pytest.approx(7.2)
    f = om.forecast(19.27, 75.64, 3, today=TODAY, session=_Session())
    assert all(d > TODAY for d in f)
    assert f[TODAY + timedelta(days=1)]["soil_moisture"] == pytest.approx((1 * 0.1 + 2 * 0.2 + 6 * 0.4) / 9)


def test_refused_variables_retry_with_core_list_and_key_uses_customer_api(monkeypatch):
    s = _Session(refuse_first=True)
    om.daily_weather(19.27, 75.64, TODAY - timedelta(days=30), TODAY - timedelta(days=29), today=TODAY, session=s)
    assert s.calls[1][1]["daily"] == ",".join(om.CORE_DAILY)
    om._memo.clear()
    from config import PipelineConfig

    monkeypatch.setattr(PipelineConfig, "OPEN_METEO_API_KEY", "k")
    s2 = _Session()
    om.daily_weather(19.27, 75.64, TODAY - timedelta(days=30), TODAY - timedelta(days=29), today=TODAY, session=s2)
    assert s2.calls[0][0] == om.CUSTOMER_ARCHIVE_URL and s2.calls[0][1]["apikey"] == "k"


def test_engine_gap_fill_only_touches_what_is_missing():
    from monitoring_package import ensure_importable

    ensure_importable()
    from src.models import WeatherDay
    from src.observe import _merge_open_meteo

    d1, d2, d3 = date(2026, 11, 1), date(2026, 11, 2), date(2026, 11, 3)
    days = {d1: WeatherDay(date=d1, rain_p50=4.0, tmax=33.0, vpd=0.9), d2: WeatherDay(date=d2)}
    frame = {d: {"tmax": 30.0, "tmin": 20.0, "tmean": 25.0, "rain": 9.0, "vpd": 1.6, "et0": 4.4, "sw_rad": 18.0,
                 "soil_moisture": 0.25} for d in (d1, d2, d3)}
    _merge_open_meteo(days, frame, tempered={d1}, gauged={d1}, power_tempered={d2}, power_gauged=set())
    assert days[d1].tmax == 33.0 and days[d1].rain_p50 == 4.0 and days[d1].vpd == 0.9     # Earth Engine kept
    assert days[d2].tmax != 30.0 and days[d2].rain_p50 == 9.0 and days[d2].vpd == 1.6     # POWER temp kept
    assert days[d3].tmax == 30.0 and days[d3].par == pytest.approx(0.48 * 18.0)          # new day filled


def test_credit_weather_falls_back_to_open_meteo(monkeypatch):
    from data_acquisition.weather_analyzer import WeatherAnalyzer

    wa = WeatherAnalyzer.__new__(WeatherAnalyzer)
    monkeypatch.setattr(wa, "_fetch_power", lambda *a: __import__("pandas").DataFrame(), raising=False)
    monkeypatch.setattr(om, "daily_weather", lambda lat, lon, s, e, **k: {
        date(2026, 8, 1): {"tmean": 27.0, "tmax": 31.0, "tmin": 23.0, "rain": 12.0, "rh_mean": 80.0,
                           "wind_mean": 10.0, "forecast": False},
        date(2026, 8, 2): {"tmax": 30.0, "forecast": True}})
    df = wa._fetch_weather_data(19.27, 75.64, "2026-08-01", "2026-08-02")
    assert wa._last_weather_source == "open_meteo" and list(df.index.strftime("%Y-%m-%d")) == ["2026-08-01"]
    assert set(df.columns) >= {"T2M", "T2M_MAX", "T2M_MIN", "PRECTOTCORR", "RH2M", "WS2M"}
    assert df["WS2M"].iloc[0] == pytest.approx(10.0 / 3.6 * 0.748)
