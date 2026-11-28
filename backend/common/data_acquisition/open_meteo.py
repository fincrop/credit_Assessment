"""Open-Meteo weather: the fallback for days the primary sources do not cover yet, and the forecast.

Primary weather stays where it was: Earth Engine CHIRPS / ERA5-Land / IMERG for
the monitoring engine and NASA POWER for the credit pipeline. Those lag (CHIRPS
about three weeks, ERA5-Land about five days, POWER about three), so the most
recent days of a season are often empty. Open-Meteo fills those gaps and supplies
the 16-day forecast used for risk windows (never for sowing or stress science).

Endpoint rule (same as the earlier pipeline):
  * dates older than ``ARCHIVE_LAG_DAYS`` (5)  -> archive API  (``start_date`` / ``end_date``)
  * the last 5 days and the future             -> forecast API (``past_days`` / ``forecast_days`` <= 16)

Every request sends latitude, longitude, daily, hourly, ``timezone=auto`` (any
location works without regional setup) and ``wind_speed_unit=kmh``. The variable
lists differ per endpoint because each API refuses variables it does not have;
if a list is refused, the call retries with a core list.

Settings live in ``config.PipelineConfig`` (``OPEN_METEO_*``), not in .env. The
free API is used (non-commercial terms); setting ``OPEN_METEO_API_KEY`` there to a
paid key switches to the customer endpoints.

Output: one dict per day, normalised keys::

    tmax tmin tmean (degC)  rain (mm)  rain_prob (%)  rh_mean rh_max rh_min (%)
    dewpoint (degC)  vpd (kPa)  et0 (mm)  sw_rad (MJ/m2)  soil_moisture (m3/m3)
    wind_max gust_max wind_mean (km/h, 10 m)  wind_dir (deg)  uv  weather_code  humid_hours (h RH>=90)
    sunrise sunset  source  forecast (bool)
"""
from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from typing import Any, Optional

logger = logging.getLogger(__name__)

try:
    from config import PipelineConfig as _C
except ImportError:  # pragma: no cover - used without the backend config
    _C = None


def _cfg(name: str, default):
    return getattr(_C, name, default) if _C is not None else default


ARCHIVE_URL = _cfg("OPEN_METEO_ARCHIVE_URL", "https://archive-api.open-meteo.com/v1/archive")
FORECAST_URL = _cfg("OPEN_METEO_FORECAST_URL", "https://api.open-meteo.com/v1/forecast")
CUSTOMER_ARCHIVE_URL = _cfg("OPEN_METEO_CUSTOMER_ARCHIVE_URL", "https://customer-archive-api.open-meteo.com/v1/archive")
CUSTOMER_FORECAST_URL = _cfg("OPEN_METEO_CUSTOMER_FORECAST_URL", "https://customer-api.open-meteo.com/v1/forecast")
ARCHIVE_LAG_DAYS = int(_cfg("OPEN_METEO_ARCHIVE_LAG_DAYS", 5))
OVERLAP_DAYS = 4                 # forecast past_days also covers the archive's publishing lag
MAX_FORECAST_DAYS = int(_cfg("OPEN_METEO_MAX_FORECAST_DAYS", 16))
MAX_PAST_DAYS = 92
TIMEOUT_S = int(_cfg("OPEN_METEO_TIMEOUT_S", 30))
TIMEZONE = _cfg("OPEN_METEO_TIMEZONE", "auto")
WIND_UNIT = _cfg("OPEN_METEO_WIND_UNIT", "kmh")
RETRIES = 3

# Shared daily variables (both APIs).
_DAILY_COMMON = [
    "temperature_2m_max", "temperature_2m_min", "apparent_temperature_max", "apparent_temperature_min",
    "precipitation_sum", "rain_sum", "precipitation_hours", "wind_speed_10m_max", "wind_gusts_10m_max",
    "wind_direction_10m_dominant", "sunrise", "sunset", "weather_code", "et0_fao_evapotranspiration",
    "shortwave_radiation_sum",
]
FORECAST_DAILY = _DAILY_COMMON + ["precipitation_probability_max", "uv_index_max"]
ARCHIVE_DAILY = _DAILY_COMMON + ["temperature_2m_mean"]

_HOURLY_COMMON = [
    "temperature_2m", "relative_humidity_2m", "dew_point_2m", "precipitation", "weather_code", "cloud_cover",
    "wind_speed_10m", "direct_radiation", "shortwave_radiation", "vapour_pressure_deficit",
]
FORECAST_HOURLY = _HOURLY_COMMON + ["precipitation_probability", "visibility", "soil_moisture_0_to_1cm",
                                    "soil_moisture_1_to_3cm", "soil_moisture_3_to_9cm"]
ARCHIVE_HOURLY = _HOURLY_COMMON + ["soil_moisture_0_to_7cm"]

CORE_DAILY = ["temperature_2m_max", "temperature_2m_min", "precipitation_sum", "et0_fao_evapotranspiration"]
CORE_HOURLY = ["temperature_2m", "relative_humidity_2m"]

_memo: dict[tuple, dict[date, dict]] = {}


def _urls() -> tuple[str, str, Optional[str]]:
    key = (_cfg("OPEN_METEO_API_KEY", None) or "").strip() or None
    if key:
        return CUSTOMER_ARCHIVE_URL, CUSTOMER_FORECAST_URL, key
    return ARCHIVE_URL, FORECAST_URL, None


def _get(url: str, params: dict, session: Any = None) -> Optional[dict]:
    """GET with retries; on a refused variable list retry once with the core list."""
    if session is None:
        import requests

        session = requests
    tried_core = False
    for attempt in range(RETRIES):
        try:
            resp = session.get(url, params=params, timeout=TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - network: retry, then give up quietly
            logger.debug("Open-Meteo request failed (%s)", exc)
            time.sleep(min(4, 2 ** attempt))
            continue
        if resp.status_code == 200:
            return resp.json()
        if resp.status_code == 400 and not tried_core:
            logger.info("Open-Meteo refused the variable list (%s); retrying with the core list",
                        str(getattr(resp, "text", ""))[:160])
            params = {**params, "daily": ",".join(CORE_DAILY), "hourly": ",".join(CORE_HOURLY)}
            tried_core = True
            continue
        if resp.status_code in (429, 500, 502, 503, 504):
            time.sleep(min(8, 2 ** (attempt + 1)))
            continue
        logger.warning("Open-Meteo HTTP %s: %s", resp.status_code, str(getattr(resp, "text", ""))[:200])
        return None
    return None


def _mean(values: list) -> Optional[float]:
    vals = [float(v) for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def _parse(payload: Optional[dict], source: str, forecast_after: Optional[date]) -> dict[date, dict]:
    """Daily rows from an Open-Meteo answer; hourly values aggregated per local day."""
    if not payload:
        return {}
    out: dict[date, dict] = {}
    daily = payload.get("daily") or {}
    for i, stamp in enumerate(daily.get("time") or []):
        day = date.fromisoformat(stamp[:10])

        def d(name):
            seq = daily.get(name)
            return seq[i] if seq and i < len(seq) else None

        tmax, tmin = d("temperature_2m_max"), d("temperature_2m_min")
        row = {
            "tmax": tmax, "tmin": tmin, "tmean": d("temperature_2m_mean"),
            "apparent_tmax": d("apparent_temperature_max"), "apparent_tmin": d("apparent_temperature_min"),
            "rain": d("precipitation_sum"), "rain_only": d("rain_sum"), "rain_hours": d("precipitation_hours"),
            "rain_prob": d("precipitation_probability_max"),
            "et0": d("et0_fao_evapotranspiration"), "sw_rad": d("shortwave_radiation_sum"),
            "wind_max": d("wind_speed_10m_max"), "gust_max": d("wind_gusts_10m_max"),
            "wind_dir": d("wind_direction_10m_dominant"), "uv": d("uv_index_max"),
            "weather_code": d("weather_code"), "sunrise": d("sunrise"), "sunset": d("sunset"),
            "source": source, "forecast": bool(forecast_after and day > forecast_after),
        }
        out[day] = row
    hourly = payload.get("hourly") or {}
    by_day: dict[date, dict[str, list]] = {}
    for i, stamp in enumerate(hourly.get("time") or []):
        day = date.fromisoformat(stamp[:10])
        bucket = by_day.setdefault(day, {})
        for name, seq in hourly.items():
            if name != "time" and isinstance(seq, list) and i < len(seq):
                bucket.setdefault(name, []).append(seq[i])
    for day, h in by_day.items():
        row = out.setdefault(day, {"source": source, "forecast": bool(forecast_after and day > forecast_after)})
        rh = [v for v in h.get("relative_humidity_2m", []) if v is not None]
        row["rh_mean"] = _mean(rh)
        row["rh_max"] = max(rh) if rh else None
        row["rh_min"] = min(rh) if rh else None
        row["humid_hours"] = sum(1 for v in rh if v >= 90) if rh else None
        row["dewpoint"] = _mean(h.get("dew_point_2m", []))
        row["vpd"] = _mean(h.get("vapour_pressure_deficit", []))
        row["cloud_cover"] = _mean(h.get("cloud_cover", []))
        row["wind_mean"] = _mean(h.get("wind_speed_10m", []))
        if row.get("tmean") is None:
            row["tmean"] = _mean(h.get("temperature_2m", []))
        if "soil_moisture_0_to_7cm" in h:
            row["soil_moisture"] = _mean(h["soil_moisture_0_to_7cm"])
        else:                                           # forecast layers, thickness-weighted to ~0-9 cm
            parts = [(1, _mean(h.get("soil_moisture_0_to_1cm", []))), (2, _mean(h.get("soil_moisture_1_to_3cm", []))),
                     (6, _mean(h.get("soil_moisture_3_to_9cm", [])))]
            parts = [(w, v) for w, v in parts if v is not None]
            row["soil_moisture"] = sum(w * v for w, v in parts) / sum(w for w, _ in parts) if parts else None
        if row.get("rain") is None and h.get("precipitation"):
            row["rain"] = sum(v for v in h["precipitation"] if v is not None)
    for row in out.values():
        if row.get("tmean") is None and row.get("tmax") is not None and row.get("tmin") is not None:
            row["tmean"] = (row["tmax"] + row["tmin"]) / 2.0
    return out


def _base(lat: float, lon: float, daily: list[str], hourly: list[str], key: Optional[str]) -> dict:
    params = {"latitude": round(float(lat), 4), "longitude": round(float(lon), 4),
              "daily": ",".join(daily), "hourly": ",".join(hourly), "timezone": TIMEZONE, "wind_speed_unit": WIND_UNIT}
    if key:
        params["apikey"] = key
    return params


def daily_weather(lat: float, lon: float, start: date, end: date, *, today: Optional[date] = None,
                  session: Any = None) -> dict[date, dict]:
    """Daily weather for ``start..end`` (inclusive): archive for old days, forecast API for recent and future."""
    today = today or date.today()
    key_memo = (round(lat, 3), round(lon, 3), start, end, today)
    if key_memo in _memo:
        return _memo[key_memo]
    archive_url, forecast_url, key = _urls()
    out: dict[date, dict] = {}
    cutoff = today - timedelta(days=ARCHIVE_LAG_DAYS)
    if start < cutoff:
        a_end = min(end, cutoff - timedelta(days=1))
        params = {**_base(lat, lon, ARCHIVE_DAILY, ARCHIVE_HOURLY, key),
                  "start_date": start.isoformat(), "end_date": a_end.isoformat()}
        out.update(_parse(_get(archive_url, params, session), "open_meteo_archive", None))
    if end >= cutoff - timedelta(days=OVERLAP_DAYS):
        # The archive publishes with a lag of a few days: let the forecast API's
        # past_days overlap it and fill only the days the archive did not return.
        f_start = max(start, cutoff - timedelta(days=OVERLAP_DAYS))
        past = min(MAX_PAST_DAYS, max(0, (today - f_start).days))
        ahead = min(MAX_FORECAST_DAYS, max(1, (end - today).days + 2))      # +1: local date may run ahead
        params = {**_base(lat, lon, FORECAST_DAILY, FORECAST_HOURLY, key), "past_days": past, "forecast_days": ahead}
        rows = _parse(_get(forecast_url, params, session), "open_meteo_forecast", today)
        for d, r in rows.items():
            if f_start <= d <= end and (d not in out or out[d].get("tmax") is None):
                out[d] = r
    out = {d: r for d, r in sorted(out.items()) if start <= d <= end}
    _memo[key_memo] = out
    return out


def forecast(lat: float, lon: float, days: int = MAX_FORECAST_DAYS, *, today: Optional[date] = None,
             session: Any = None) -> dict[date, dict]:
    """The next ``days`` days (<= 16), today excluded."""
    today = today or date.today()
    days = max(1, min(MAX_FORECAST_DAYS, int(days)))
    rows = daily_weather(lat, lon, today + timedelta(days=1), today + timedelta(days=days), today=today,
                         session=session)
    return {d: r for d, r in rows.items() if d > today}
