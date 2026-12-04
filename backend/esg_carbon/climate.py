"""Physical climate-risk exposure per farm and per portfolio (lenders; RBI climate directions 2025).

Four hazards from long open climate records, each scored 0-100 from a stated metric:

* drought     how often the June-September monsoon fell below 80% of the farm's own
              1991-2020 mean (IMD's "deficient" mark), and its year-to-year variability
              (CHIRPS daily, about 5 km). Relative to the farm's own climate, so no region
              needs its own settings.
* heat        days a year with a maximum of 40 C or more (IMD heatwave mark for the plains),
              last ten years, with the change from the decade before (ERA5-Land, about 9 km).
* heavy_rain  days a year with 64.5 mm or more (IMD "heavy rain"), 1991 onwards (CHIRPS).
* flood       how often surface water was seen on the farm since 1984 (JRC Global Surface
              Water occurrence, 30 m): flooding or waterlogging.

The exposure index is a weighted mean of the hazard scores (weights below), with reason
codes for every hazard at medium or high. Historical exposure, not a forecast, not a credit
score, and never a rupee figure. Climate grids are coarser than a farm: neighbouring farms
share most of their numbers, and gridded rain smooths extremes, so heavy-rain days are a
lower bound.
"""
from __future__ import annotations

import logging
import statistics
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple

from esg_carbon.checks import ALGORITHM_VERSION, _ensure_ee

logger = logging.getLogger(__name__)

RAIN_YEARS = (1991, date.today().year - 1)
NORMAL_YEARS = (1991, 2020)
HEAT_RECENT = 10
DEFICIENT = 0.80               # IMD: more than 20% below normal is "deficient"
HEAT_C = 40.0
HEAVY_MM = 64.5

# metric -> (medium threshold, high threshold); scores 0-40 below medium, 40-70 to high, 70-100 above
HAZARDS = {
    "drought": {"weight": 0.35, "medium": 0.15, "high": 0.30, "metric": "share of deficient monsoons"},
    "heat": {"weight": 0.25, "medium": 10.0, "high": 30.0, "metric": "days a year at 40 C or more (last 10 years)"},
    "heavy_rain": {"weight": 0.20, "medium": 1.0, "high": 3.0, "metric": "days a year with 64.5 mm or more"},
    "flood": {"weight": 0.20, "medium": 5.0, "high": 25.0, "metric": "surface-water occurrence on the farm (%)"},
}
LEVELS = ((35, "low"), (60, "medium"), (101, "high"))

LIMITATION = (
    "Historical exposure from open climate records (CHIRPS 5 km rain, ERA5-Land 9 km temperature, JRC "
    "surface water 30 m). Not a forecast, not a credit score and not a loss estimate. Grids are coarser "
    "than farms and gridded rain smooths extremes (heavy-rain days are a lower bound); irrigation, crop "
    "choice and insurance change the real impact."
)

# Stats: items -> {pid: {"monsoon": {year: mm}, "heavy_days": {year: n}, "hot_days": {year: n}, "water_occurrence": %},
#                  "_datasets": [...]}
ClimateStats = Callable[[List[Tuple[str, dict]]], Dict[str, Any]]


def score(value: Optional[float], medium: float, high: float) -> Optional[float]:
    if value is None:
        return None
    if value < medium:
        return round(40 * value / medium, 1) if medium > 0 else 0.0
    if value < high:
        return round(40 + 30 * (value - medium) / (high - medium), 1)
    return round(min(100.0, 70 + 30 * (value - high) / high), 1)


def level(s: Optional[float]) -> Optional[str]:
    if s is None:
        return None
    return next(name for cut, name in LEVELS if s < cut)


def assess(s: Dict[str, Any]) -> Dict[str, Any]:
    monsoon = {int(y): v for y, v in (s.get("monsoon") or {}).items() if v is not None}
    normal = [v for y, v in monsoon.items() if NORMAL_YEARS[0] <= y <= NORMAL_YEARS[1]]
    metrics: Dict[str, Any] = {}
    if len(normal) >= 15:
        mean = statistics.fmean(normal)
        deficient = [y for y, v in sorted(monsoon.items()) if v < DEFICIENT * mean]
        metrics["drought"] = {"value": round(len(deficient) / len(monsoon), 3), "monsoon_mean_mm": round(mean),
                              "cv": round(statistics.pstdev(normal) / mean, 3) if mean else None,
                              "deficient_years": deficient[-10:], "years": len(monsoon)}
    heavy = [v for v in (s.get("heavy_days") or {}).values() if v is not None]
    if heavy:
        metrics["heavy_rain"] = {"value": round(statistics.fmean(heavy), 2), "years": len(heavy),
                                 "max_in_a_year": max(heavy)}
    hot = {int(y): v for y, v in (s.get("hot_days") or {}).items() if v is not None}
    if hot:
        last = max(hot)
        recent = [v for y, v in hot.items() if y > last - HEAT_RECENT]
        before = [v for y, v in hot.items() if last - 2 * HEAT_RECENT < y <= last - HEAT_RECENT]
        metrics["heat"] = {"value": round(statistics.fmean(recent), 1),
                           "previous_decade": round(statistics.fmean(before), 1) if before else None,
                           "change": round(statistics.fmean(recent) - statistics.fmean(before), 1) if before else None}
    if s.get("water_occurrence") is not None:
        metrics["flood"] = {"value": round(float(s["water_occurrence"]), 1)}
    hazards = {}
    for name, cfg in HAZARDS.items():
        m = metrics.get(name)
        sc = score(m["value"], cfg["medium"], cfg["high"]) if m else None
        hazards[name] = {**(m or {}), "metric": cfg["metric"], "score": sc, "level": level(sc),
                         "thresholds": {"medium": cfg["medium"], "high": cfg["high"]}}
    scored = [(HAZARDS[n]["weight"], h["score"]) for n, h in hazards.items() if h["score"] is not None]
    if len(scored) < 2:
        return {"verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                "result": {"summary": "Not enough climate data for this location.", "hazards": hazards}}
    index = round(sum(w * v for w, v in scored) / sum(w for w, _ in scored), 1)
    lvl = level(index)
    reasons = [f"{n.replace('_', ' ')} {h['level']} ({h['value']} {h['metric']})"
               for n, h in sorted(hazards.items(), key=lambda kv: -(kv[1]["score"] or 0))
               if h["level"] in ("medium", "high")]
    summary = (f"Exposure index {index} ({lvl})" + (": " + "; ".join(reasons) if reasons else ": no hazard above low")
               + (f". Hot days changed by {hazards['heat']['change']:+} a year versus the previous decade."
                  if hazards.get("heat", {}).get("change") is not None else "."))
    return {"verdict": f"exposure_{lvl}", "risk": {"low": "low", "medium": "review", "high": "high"}[lvl],
            "status": "available_unreviewed",
            "result": {"summary": summary, "index": index, "level": lvl, "hazards": hazards, "reason_codes": reasons,
                       "weights": {n: c["weight"] for n, c in HAZARDS.items()}}}


def run(items: List[Tuple[str, dict]], stats: Optional[ClimateStats] = None) -> Dict[str, Dict[str, Any]]:
    try:
        raw = (stats or gee_climate_stats)(items)
    except Exception as exc:  # noqa: BLE001
        logger.exception("climate stats failed")
        return {pid: {"verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                      "result": {"summary": f"Climate records could not be read: {str(exc)[:200]}"},
                      "provenance": {"algorithm_version": ALGORITHM_VERSION}} for pid, _ in items}
    datasets = raw.get("_datasets") or []
    return {pid: {**assess(raw.get(pid) or {}), "provenance": {"datasets": datasets, "algorithm_version": ALGORITHM_VERSION,
                                                              "normal_period": list(NORMAL_YEARS)}}
            for pid, _ in items}


def portfolio(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Roll-up for a lender: farms and area by level, by district, and the leading hazards.
    ``rows``: [{"district", "state", "area_ha", "index", "level", "hazards": {name: {"level"}}}]."""
    scored = [r for r in rows if r.get("index") is not None]
    if not scored:
        return {"verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                "result": {"summary": "No farm has an exposure index yet: run the farm checks first."}}
    by_level = {lv: sum(1 for r in scored if r["level"] == lv) for lv in ("low", "medium", "high")}
    area = sum(float(r.get("area_ha") or 0) for r in scored) or 0.0
    area_high = sum(float(r.get("area_ha") or 0) for r in scored if r["level"] == "high")
    districts: Dict[str, Dict[str, Any]] = {}
    for r in scored:
        key = f"{r.get('district') or 'Unknown'}, {r.get('state') or ''}".strip(", ")
        d = districts.setdefault(key, {"farms": 0, "area_ha": 0.0, "index_sum": 0.0, "high": 0})
        d["farms"] += 1
        d["area_ha"] += float(r.get("area_ha") or 0)
        d["index_sum"] += r["index"]
        d["high"] += int(r["level"] == "high")
    table = sorted(({"district": k, "farms": v["farms"], "area_ha": round(v["area_ha"], 2),
                     "mean_index": round(v["index_sum"] / v["farms"], 1), "high": v["high"]}
                    for k, v in districts.items()), key=lambda d: -d["mean_index"])
    hazard_counts = {n: sum(1 for r in scored if (r.get("hazards") or {}).get(n, {}).get("level") in ("medium", "high"))
                     for n in HAZARDS}
    mean_index = round(statistics.fmean(r["index"] for r in scored), 1)
    share_high = round(area_high / area, 3) if area else None
    top = max(hazard_counts, key=hazard_counts.get)
    summary = (f"{len(scored)} farms, mean exposure index {mean_index}; {by_level['high']} high, {by_level['medium']} medium, "
               f"{by_level['low']} low" + (f" ({share_high:.0%} of the area is high)" if share_high is not None else "")
               + f". Most common hazard at medium or high: {top.replace('_', ' ')} ({hazard_counts[top]} farms).")
    risk = "high" if by_level["high"] and (share_high or 0) >= 0.25 else "review" if by_level["high"] or by_level["medium"] else "low"
    return {"verdict": "portfolio_summarised", "risk": risk, "status": "available_unreviewed",
            "result": {"summary": summary, "farms": len(scored), "mean_index": mean_index, "by_level": by_level,
                       "area_ha": round(area, 2), "share_area_high": share_high, "by_district": table,
                       "hazard_counts": hazard_counts}}


# ------------------------------------------------------------------ Earth Engine
def gee_climate_stats(items: List[Tuple[str, dict]]) -> Dict[str, Any]:
    import ee

    _ensure_ee()
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry(g), {"pid": pid}) for pid, g in items])
    region = fc.geometry().buffer(20000)
    chirps = ee.ImageCollection("UCSB-CHG/CHIRPS/DAILY").filterBounds(region).select("precipitation")
    rain_bands = []
    for y in range(RAIN_YEARS[0], RAIN_YEARS[1] + 1):
        yr = chirps.filterDate(f"{y}-01-01", f"{y + 1}-01-01")
        rain_bands.append(yr.filter(ee.Filter.calendarRange(6, 9, "month")).sum().rename(f"m{y}"))
        rain_bands.append(yr.map(lambda i: i.gte(HEAVY_MM)).sum().rename(f"h{y}"))
    rain = ee.Image.cat(rain_bands)
    era = ee.ImageCollection("ECMWF/ERA5_LAND/DAILY_AGGR").filterBounds(region).select("temperature_2m_max")
    last = RAIN_YEARS[1]
    heat = ee.Image.cat([era.filterDate(f"{y}-01-01", f"{y + 1}-01-01").map(lambda i: i.gte(HEAT_C + 273.15)).sum().rename(f"t{y}")
                         for y in range(last - 2 * HEAT_RECENT + 1, last + 1)])
    water = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0)

    # Sample at 100 m: at the grids' own scale (5-11 km) a small farm holds no pixel centre and
    # reads as empty; at 100 m it reads the climate cell it sits in.
    r1 = rain.reduceRegions(collection=fc, reducer=ee.Reducer.mean(), scale=100).getInfo().get("features", [])
    r2 = heat.reduceRegions(collection=fc, reducer=ee.Reducer.mean(), scale=100).getInfo().get("features", [])
    r3 = water.reduceRegions(collection=fc, reducer=ee.Reducer.mean(), scale=30).getInfo().get("features", [])
    out: Dict[str, Any] = {"_datasets": [
        {"id": "UCSB-CHG/CHIRPS/DAILY", "name": "CHIRPS daily rainfall", "resolution_m": 5566,
         "role": f"monsoon totals and heavy-rain days, {RAIN_YEARS[0]}-{RAIN_YEARS[1]}"},
        {"id": "ECMWF/ERA5_LAND/DAILY_AGGR", "name": "ERA5-Land daily", "resolution_m": 11132,
         "role": f"days at 40 C or more, {last - 2 * HEAT_RECENT + 1}-{last}"},
        {"id": "JRC/GSW1_4/GlobalSurfaceWater", "name": "JRC Global Surface Water", "resolution_m": 30,
         "role": "surface-water occurrence since 1984"}]}
    for f in r1:
        p = f["properties"]
        out.setdefault(p["pid"], {})["monsoon"] = {str(y): p.get(f"m{y}") for y in range(RAIN_YEARS[0], RAIN_YEARS[1] + 1)}
        out[p["pid"]]["heavy_days"] = {str(y): p.get(f"h{y}") for y in range(RAIN_YEARS[0], RAIN_YEARS[1] + 1)}
    for f in r2:
        p = f["properties"]
        out.setdefault(p["pid"], {})["hot_days"] = {k[1:]: v for k, v in p.items() if k.startswith("t") and k[1:].isdigit()}
    for f in r3:
        p = f["properties"]
        out.setdefault(p["pid"], {})["water_occurrence"] = p.get("mean")
    return out
