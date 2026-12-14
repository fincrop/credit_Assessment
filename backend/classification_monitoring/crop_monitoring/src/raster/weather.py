"""Village weather for the raster engine: the daily record, derived quantities, and the fetch.

Moved here from the retired point engine (src/models.py, src/weather.py, src/observe.py)
without changes (P1, docs/deep-research-report-reviewed.md section 6.5), so the raster
engine depends on nothing in the point engine:

    WeatherDay        one day of village weather (rain spread, temperature, VPD, PAR, ET0, ...)
    finalize_day      uneven-rain flag and PAR fill / unit fix
    village_weather   CHIRPS (10 km buffer, P10/P50/P90) + IMERG storm spread + ERA5-Land
                      (15 km buffer) + MODIS LST, then NASA POWER and Open-Meteo fill the gaps
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import acos, cos, exp, pi, radians, sin, sqrt
from typing import Any, Optional

logger = logging.getLogger(__name__)

ERA5_COLLECTION = "ECMWF/ERA5_LAND/DAILY_AGGR"
CHIRPS_COLLECTION = "UCSB-CHG/CHIRPS/DAILY"
IMERG_COLLECTION = "NASA/GPM_L3/IMERG_V07"
LST_COLLECTION = "MODIS/061/MOD11A1"
POWER_URL = "https://power.larc.nasa.gov/api/temporal/daily/point"

ERA5_BANDS = [
    "temperature_2m",
    "temperature_2m_max",
    "temperature_2m_min",
    "dewpoint_temperature_2m",
    "total_precipitation_sum",
    "surface_solar_radiation_downwards_sum",
    "potential_evaporation_sum",
    "volumetric_soil_water_layer_1",
    "soil_temperature_level_1",
    "skin_temperature",
]


@dataclass
class WeatherDay:
    date: date
    rain_p10: float = 0.0
    rain_p50: float = 0.0
    rain_p90: float = 0.0
    tmean: float = 27.0
    tmax: float = 32.0
    tmin: float = 22.0
    vpd: float = 1.0
    par: float = 8.0
    et0: float = 4.0
    soil_moisture: Optional[float] = None
    skin_temp: Optional[float] = None
    soil_temp: Optional[float] = None
    lst_delta: Optional[float] = None
    uneven_rain: bool = False
    irrigation: bool = False



def vpd_kpa(t_c: float, td_c: float) -> float:
    """Saturation deficit from air temperature and dewpoint, kPa."""
    def _es(t: float) -> float:
        return 0.6108 * exp(17.27 * t / (t + 237.3))
    return max(0.0, _es(t_c) - _es(td_c))


def extraterrestrial_mj(lat_deg: float, doy: int) -> float:
    """FAO-56 extraterrestrial radiation, MJ/m2/day."""
    phi = radians(lat_deg)
    dr = 1 + 0.033 * cos(2 * pi / 365.0 * doy)
    delta = 0.409 * sin(2 * pi / 365.0 * doy - 1.39)
    # Sunset hour angle. Guard polar day/night.
    ws_arg = max(-1.0, min(1.0, -tan_phi_delta(phi, delta)))
    ws = acos(ws_arg)
    ra = (24 * 60 / pi) * 0.0820 * dr * (
        ws * sin(phi) * sin(delta) + cos(phi) * cos(delta) * sin(ws)
    )
    return max(ra, 0.0)


def tan_phi_delta(phi: float, delta: float) -> float:
    c = cos(phi) * cos(delta)
    if abs(c) < 1e-6:
        return 0.0
    return sin(phi) * sin(delta) / c


def par_from_temperature(lat_deg: float, day: date, tmax: float, tmin: float) -> float:
    """PAR (MJ/m2) from the Hargreaves radiation estimate when ERA5 shortwave is missing."""
    ra = extraterrestrial_mj(lat_deg, day.timetuple().tm_yday)
    rs = 0.16 * sqrt(max(tmax - tmin, 0.0)) * ra
    return max(0.5, 0.48 * rs)


def finalize_day(row: WeatherDay, latitude: float | None) -> WeatherDay:
    if row.rain_p90 > row.rain_p50 + 8.0:
        row.uneven_rain = True
    if row.par <= 0 and latitude is not None:
        row.par = par_from_temperature(latitude, row.date, row.tmax, row.tmin)
    elif row.par > 40:
        # ERA5 shortwave arrives as J/m2. PAR is about half, in MJ/m2.
        row.par = 0.5 * row.par / 1e6
    return row


def _merge_power(
    days: dict[date, WeatherDay],
    frame: dict[date, dict],
    tempered: set[date],
    gauged: set[date],
) -> None:
    """Fill days Earth Engine left empty. Existing CHIRPS and ERA5 values stay."""
    for day, row in frame.items():
        slot = days.get(day)
        if slot is None:
            slot = WeatherDay(date=day)
            days[day] = slot
        if day not in tempered and row.get("tmean") is not None:
            slot.tmean = float(row["tmean"])
            if row.get("tmax") is not None:
                slot.tmax = float(row["tmax"])
            if row.get("tmin") is not None:
                slot.tmin = float(row["tmin"])
        if day not in gauged and row.get("rain") is not None:
            rain = float(row["rain"])
            slot.rain_p10 = rain
            slot.rain_p50 = rain
            slot.rain_p90 = rain


def _open_meteo_frame(lat: float, lon: float, start: date, end: date) -> dict[date, dict]:
    """Open-Meteo archive / recent days (backend data_acquisition.open_meteo); {} when unavailable."""
    try:
        from data_acquisition import open_meteo
    except ImportError:          # engine used on its own, without the backend on sys.path
        return {}
    try:
        rows = open_meteo.daily_weather(lat, lon, start, min(end, date.today()))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Open-Meteo skipped: %s", exc)
        return {}
    return {d: r for d, r in rows.items() if not r.get("forecast")}     # observations only, never forecast


def _merge_open_meteo(
    days: dict[date, WeatherDay],
    frame: dict[date, dict],
    tempered: set[date],
    gauged: set[date],
    power_tempered: set[date],
    power_gauged: set[date],
) -> None:
    """Last fallback: fill what Earth Engine and NASA POWER left empty (usually the most recent days).

    Temperature and rain only where neither filled them; VPD, ET0, radiation and
    soil moisture wherever ERA5 did not (POWER carries none of them).
    """
    for day, row in frame.items():
        slot = days.get(day)
        if slot is None:
            slot = WeatherDay(date=day)
            days[day] = slot
        if day not in tempered and day not in power_tempered and row.get("tmean") is not None:
            slot.tmean = float(row["tmean"])
            if row.get("tmax") is not None:
                slot.tmax = float(row["tmax"])
            if row.get("tmin") is not None:
                slot.tmin = float(row["tmin"])
        if day not in gauged and day not in power_gauged and row.get("rain") is not None:
            rain = float(row["rain"])
            slot.rain_p10 = slot.rain_p50 = slot.rain_p90 = rain
        if day not in tempered:
            if row.get("vpd") is not None:
                slot.vpd = float(row["vpd"])
            if row.get("et0") is not None:
                slot.et0 = float(row["et0"])
            if row.get("sw_rad") is not None:
                slot.par = 0.48 * float(row["sw_rad"])          # MJ/m2 shortwave -> PAR
            if row.get("soil_moisture") is not None:
                slot.soil_moisture = float(row["soil_moisture"])


def _power_frame(lat: float, lon: float, start: date, end: date) -> dict[date, dict]:
    import json
    from urllib.parse import urlencode
    from urllib.request import urlopen

    end = min(end, date.today() - timedelta(days=3))
    if end <= start:
        return {}
    query = urlencode({
        "parameters": "T2M,T2M_MAX,T2M_MIN,PRECTOTCORR",
        "community": "AG",
        "latitude": round(lat, 4),
        "longitude": round(lon, 4),
        "start": start.strftime("%Y%m%d"),
        "end": end.strftime("%Y%m%d"),
        "format": "JSON",
    })
    try:
        with urlopen(POWER_URL + "?" + query, timeout=45) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        logger.warning("NASA POWER skipped: %s", exc)
        return {}
    params = (payload.get("properties") or {}).get("parameter") or {}
    frame: dict[date, dict] = {}
    for key, attr in (
        ("T2M", "tmean"),
        ("T2M_MAX", "tmax"),
        ("T2M_MIN", "tmin"),
        ("PRECTOTCORR", "rain"),
    ):
        for stamp, value in (params.get(key) or {}).items():
            day = _parse_day(f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}")
            number = _f(value)
            if day is None or number is None or number <= -900:
                continue
            frame.setdefault(day, {})[attr] = number
    return frame


def village_weather(
    ee, geom, start: date, end: date, latitude: float,
    storms: bool = True, longitude: float | None = None,
) -> list[WeatherDay]:
    start_s, end_s = start.isoformat(), (end + timedelta(days=1)).isoformat()
    rain_buf = geom.buffer(10_000)
    era_buf = geom.buffer(15_000)
    chirps = _daily_reduce(
        ee,
        ee.ImageCollection(CHIRPS_COLLECTION).filterDate(start_s, end_s).select("precipitation"),
        rain_buf,
        5000,
        ee.Reducer.percentile([10, 50, 90]),
    )
    era = _daily_reduce(
        ee,
        ee.ImageCollection(ERA5_COLLECTION).filterDate(start_s, end_s).select(ERA5_BANDS),
        era_buf,
        11000,
        ee.Reducer.mean(),
    )
    imerg = _imerg_daily(ee, rain_buf, start_s, end_s) if storms else []
    lst = _modis_lst(ee, era_buf, start_s, end_s)

    days: dict[date, WeatherDay] = {}
    gauged: set[date] = set()
    tempered: set[date] = set()
    for row in chirps:
        day = _parse_day(row.get("date"))
        if day is None:
            continue
        days[day] = WeatherDay(
            date=day,
            rain_p10=_f(row.get("precipitation_p10")) or 0.0,
            rain_p50=_f(row.get("precipitation_p50")) or 0.0,
            rain_p90=_f(row.get("precipitation_p90")) or 0.0,
        )
        gauged.add(day)
    for row in imerg:
        day = _parse_day(row.get("date"))
        if day is None:
            continue
        slot = days.setdefault(day, WeatherDay(date=day))
        # IMERG is the storm-spread check. Keep CHIRPS as the seasonal amount
        # when it exists; fill from IMERG when the gauge product is empty.
        p10 = _f(row.get("rain_p10"))
        p50 = _f(row.get("rain_p50"))
        p90 = _f(row.get("rain_p90"))
        if slot.rain_p50 == 0 and p50:
            slot.rain_p10, slot.rain_p50, slot.rain_p90 = p10 or 0, p50, p90 or p50
        elif p90 is not None:
            slot.rain_p90 = max(slot.rain_p90, p90)
            if p10 is not None:
                slot.rain_p10 = min(slot.rain_p10, p10) if slot.rain_p10 else p10

    for row in era:
        day = _parse_day(row.get("date"))
        if day is None:
            continue
        slot = days.setdefault(day, WeatherDay(date=day))
        t = _kelvin(row.get("temperature_2m"))
        tmax = _kelvin(row.get("temperature_2m_max"))
        tmin = _kelvin(row.get("temperature_2m_min"))
        td = _kelvin(row.get("dewpoint_temperature_2m"))
        if t is not None:
            slot.tmean = t
            tempered.add(day)
        if tmax is not None:
            slot.tmax = tmax
        if tmin is not None:
            slot.tmin = tmin
        if t is not None and td is not None:
            slot.vpd = vpd_kpa(t, td)
        rs = _f(row.get("surface_solar_radiation_downwards_sum"))
        if rs is not None:
            slot.par = 0.48 * rs / 1e6
        et = _f(row.get("potential_evaporation_sum"))
        if et is not None:
            slot.et0 = abs(et) * 1000.0
        slot.soil_moisture = _f(row.get("volumetric_soil_water_layer_1"))
        slot.soil_temp = _kelvin(row.get("soil_temperature_level_1"))
        slot.skin_temp = _kelvin(row.get("skin_temperature"))

    for row in lst:
        day = _parse_day(row.get("date"))
        if day is None or day not in days:
            continue
        lst_c = _f(row.get("LST_Day_1km"))
        if lst_c is None:
            continue
        # MODIS scale 0.02 K.
        if lst_c > 150:
            lst_c = lst_c * 0.02 - 273.15
        days[day].lst_delta = lst_c - days[day].tmax

    if longitude is not None:
        power = _power_frame(latitude, longitude, start, end)
        _merge_power(days, power, tempered, gauged)
        _merge_open_meteo(days, _open_meteo_frame(latitude, longitude, start, end), tempered, gauged,
                          {d for d, r in power.items() if r.get("tmean") is not None},
                          {d for d, r in power.items() if r.get("rain") is not None})

    out = [finalize_day(days[k], latitude) for k in sorted(days)]
    return out


def _daily_reduce(ee, collection, region, scale: int, reducer) -> list[dict]:
    try:
        def _annotate(img):
            stats = img.reduceRegion(
                reducer=reducer, geometry=region, scale=scale,
                bestEffort=True, maxPixels=1e8,
            )
            return img.set(stats).set("date", img.date().format("YYYY-MM-dd"))

        annotated = collection.map(_annotate)
        # Property names are unknown until the first image exists. Pull a
        # dictionary of every property via aggregate_array of the known ones
        # plus date, then zip client-side.
        probe = annotated.limit(1).first()
        names = _getinfo(probe.propertyNames()) or []
        names = [n for n in names if n not in ("system:index", "system:time_start", "system:footprint")]
        if "date" not in names:
            names.append("date")
        payload = {n: annotated.aggregate_array(n) for n in names}
        raw = _getinfo(ee.Dictionary(payload)) or {}
    except Exception:
        return []
    dates = raw.get("date") or []
    rows = []
    for i, day in enumerate(dates):
        row = {"date": day}
        for key, values in raw.items():
            if key == "date" or not isinstance(values, list) or i >= len(values):
                continue
            row[key] = values[i]
        rows.append(row)
    return rows


def _imerg_daily(ee, region, start: str, end: str) -> list[dict]:
    """Half-hourly IMERG summed to a daily spread. Failure leaves CHIRPS in charge."""
    try:
        col = ee.ImageCollection(IMERG_COLLECTION).filterDate(start, end).select("precipitation")
        n = int(_getinfo(ee.Date(end).difference(ee.Date(start), "day")) or 0)
        if n <= 0 or n > 400:
            return []

        def one(offset):
            day = ee.Date(start).advance(offset, "day")
            # mm/hr at 30-minute steps.
            total = col.filterDate(day, day.advance(1, "day")).map(lambda i: i.multiply(0.5)).sum()
            stats = total.rename("rain").reduceRegion(
                reducer=ee.Reducer.percentile([10, 50, 90]),
                geometry=region, scale=10000, bestEffort=True, maxPixels=1e8,
            )
            return ee.Feature(None, stats).set("date", day.format("YYYY-MM-dd"))

        fc = ee.FeatureCollection(ee.List.sequence(0, n - 1).map(one))
        info = _getinfo(fc) or {}
    except Exception:
        return []
    rows = []
    for feat in info.get("features", []):
        props = feat.get("properties") or {}
        rows.append({
            "date": props.get("date"),
            "rain_p10": props.get("rain_p10"),
            "rain_p50": props.get("rain_p50"),
            "rain_p90": props.get("rain_p90"),
        })
    return rows


def _modis_lst(ee, region, start: str, end: str) -> list[dict]:
    try:
        col = (ee.ImageCollection(LST_COLLECTION)
               .filterDate(start, end)
               .select("LST_Day_1km")
               .map(lambda img: img.multiply(0.02).subtract(273.15).copyProperties(img, ["system:time_start"])))
        return _daily_reduce(ee, col, region, 1000, ee.Reducer.mean())
    except Exception:
        return []


def _getinfo(obj) -> Any:
    """One quiet retry. The Earth Engine client has already backed off on HTTP 429."""
    last = None
    for attempt in range(2):
        try:
            return obj.getInfo()
        except Exception as exc:  # noqa: BLE001
            last = exc
            message = str(exc).lower()
            transient = any(token in message for token in (
                "concurrent", "rate", "quota", "timed out", "timeout", "deadline",
                "internal", "backend", "503", "429", "temporar", "unavailable",
            ))
            if not transient or attempt == 1:
                break
            time.sleep(20)
    raise RuntimeError(str(last)[:300])


def _parse_day(value) -> Optional[date]:
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _f(value) -> Optional[float]:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def _kelvin(value) -> Optional[float]:
    number = _f(value)
    if number is None:
        return None
    if number > 150:
        return number - 273.15
    return number
