"""Rice seasons and flooding from a Sentinel-1 series (VM0051 evidence).

Sentinel-1 C-band sees through monsoon cloud. A transplanted or flooded rice field shows
very low VV backscatter (open water reflects the radar away), then VH rises as the canopy
grows, peaks, and falls at harvest. From that signature per field we report:

* rice seasons detected and how many per calendar year (applicability condition 6),
* flooding at establishment, the establishment and harvest estimates, and the season length
  (the cultivation period ``Lt`` that QA3 uses, as an estimate to confirm against records),
* whether the radar revisit is dense enough to see AWD dry periods. VM0051 Appendix 4
  cites 2-4 day imagery for 4-5 day dry periods; at Sentinel-1's 6-12 days, dry periods are
  **not** claimed and the check asks for the farmer logbook and field water-tube readings.

Thresholds are screening values from rice SAR literature, stored with the result so a
reviewer sees what was used. Rainfed and deep-water systems (excluded by VM0051) are not
separated from irrigated rice by this signature alone.
"""
from __future__ import annotations

import logging
import statistics
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

FLOOD_VV_DB = -15.0           # VV below this, or VH below FLOOD_VH_DB: water at the surface
FLOOD_VH_DB = -22.0           # (field means; single 10 m pixels of open water go far lower)
MAX_SEASON_DAYS = 170         # longer "seasons" mean a following crop hides the rice harvest
GROWTH_VH_RISE_DB = 4.0       # VH rise from the flooded state that marks a growing canopy
GROWTH_WINDOW = (25, 110)     # days after establishment within which the canopy peak must come
HARVEST_VH_DROP_DB = 3.0      # VH drop after the peak that marks harvest
MIN_OBS = 10
AWD_OBSERVABLE_GAP_DAYS = 4   # Appendix 4 example: 2-4 day imagery for 4-5 day dry periods
ALGORITHM_VERSION = "esg-rice-1"

# S1Series: [(parcel_id, geometry)], start, end -> {parcel_id: [(iso date, vv_db, vh_db), ...]}
S1Series = Callable[[List[Tuple[str, dict]], date, date], Dict[str, List[Tuple[str, float, float]]]]


def _d(s: str) -> date:
    return date.fromisoformat(s[:10])


def _flooded(vv: float, vh: float) -> bool:
    return vv < FLOOD_VV_DB or vh < FLOOD_VH_DB


def detect_seasons(series: List[Tuple[str, float, float]]) -> List[Dict[str, Any]]:
    """Rice seasons in a dated (vv, vh) series: flooded establishment, canopy peak, harvest."""
    obs = sorted((_d(d), vv, vh) for d, vv, vh in series if vv is not None and vh is not None)
    seasons: List[Dict[str, Any]] = []
    i = 0
    while i < len(obs):
        d0, vv0, vh0 = obs[i]
        if not _flooded(vv0, vh0):
            i += 1
            continue
        # the flooded spell: consecutive flooded looks; establishment is its last one
        j = i
        while j + 1 < len(obs) and _flooded(obs[j + 1][1], obs[j + 1][2]) and (obs[j + 1][0] - obs[j][0]).days <= 24:
            j += 1
        flood_start, est, vh_flood = obs[i][0], obs[j][0], min(o[2] for o in obs[i:j + 1])
        lo, hi = est + timedelta(days=GROWTH_WINDOW[0]), est + timedelta(days=GROWTH_WINDOW[1])
        window = [o for o in obs[j + 1:] if lo <= o[0] <= hi]
        if not window:
            i = j + 1
            continue
        peak = max(window, key=lambda o: o[2])
        if peak[2] - vh_flood < GROWTH_VH_RISE_DB:
            i = j + 1
            continue
        after = [o for o in obs if o[0] > peak[0]]
        harvest = next((o for o in after if peak[2] - o[2] >= HARVEST_VH_DROP_DB), None)
        end = harvest[0] if harvest else None
        if end and (end - flood_start).days > MAX_SEASON_DAYS:
            end = None                   # canopy stays up: another crop follows, the harvest is not visible
        seasons.append({
            "land_prep_or_flood_start": flood_start.isoformat(), "establishment": est.isoformat(),
            "peak": peak[0].isoformat(), "harvest_estimate": end.isoformat() if end else None,
            "cultivation_days_estimate": (end - flood_start).days if end else None,
            "flood_vv_db": round(min(o[1] for o in obs[i:j + 1]), 2),
            "vh_rise_db": round(peak[2] - vh_flood, 2),
        })
        # continue after this season's harvest (or peak) so one season is not counted twice
        stop = end or peak[0]
        i = next((k for k, o in enumerate(obs) if o[0] > stop), len(obs))
    return seasons


def assess(series: List[Tuple[str, float, float]], lookback_years: Optional[List[int]] = None) -> Dict[str, Any]:
    """Check result for one field from its radar series."""
    obs = sorted(_d(d) for d, vv, vh in series if vv is not None and vh is not None)
    if len(obs) < MIN_OBS:
        return {"verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                "result": {"summary": f"Only {len(obs)} radar looks in the window; at least {MIN_OBS} are needed.",
                           "observations": len(obs)}}
    gaps = [(b - a).days for a, b in zip(obs, obs[1:])]
    seasons = detect_seasons(series)
    per_year: Dict[str, int] = {}
    for s in seasons:
        y = s["establishment"][:4]
        per_year[y] = per_year.get(y, 0) + 1
    years = lookback_years or sorted({o.year for o in obs})
    counts = [per_year.get(str(y), 0) for y in years]
    stable = len(set(c for c in counts if c)) <= 1
    median_gap = statistics.median(gaps) if gaps else None
    awd_visible = bool(gaps) and median_gap is not None and median_gap <= AWD_OBSERVABLE_GAP_DAYS
    lts = [s["cultivation_days_estimate"] for s in seasons if s["cultivation_days_estimate"]]
    if not seasons:
        verdict, risk, status = "no_rice_signal", "high", "insufficient"
        summary = ("No flooded-rice signature (flooding followed by canopy growth) in the radar series. "
                   "The field may not be irrigated rice, or the window misses the season.")
    else:
        verdict = "rice_detected"
        risk = "low" if awd_visible and stable else "review"
        status = "available_unreviewed" if awd_visible else "requires_field"
        summary = (f"{len(seasons)} flooded rice season(s) detected; "
                   + ", ".join(f"{y}: {per_year.get(str(y), 0)}" for y in years) + " per year"
                   + ("" if stable else " (the number of seasons changes between years)")
                   + (f"; season length about {round(statistics.median(lts))} days" if lts else "")
                   + (". Dry periods are visible at this revisit." if awd_visible else
                      f". Radar looks are {median_gap:.0f} days apart, too sparse to see AWD dry periods: "
                      "the farmer logbook and field water-tube readings are needed."))
    return {"verdict": verdict, "risk": risk, "status": status,
            "result": {"summary": summary, "seasons": seasons, "seasons_per_year": {str(y): per_year.get(str(y), 0) for y in years},
                       "same_seasons_each_year": stable, "observations": len(obs),
                       "median_gap_days": median_gap, "max_gap_days": max(gaps) if gaps else None,
                       "awd_dry_periods_observable": awd_visible,
                       "thresholds": {"flood_vv_db": FLOOD_VV_DB, "flood_vh_db": FLOOD_VH_DB,
                                      "growth_vh_rise_db": GROWTH_VH_RISE_DB, "max_season_days": MAX_SEASON_DAYS,
                                      "harvest_vh_drop_db": HARVEST_VH_DROP_DB}}}


LIMITATION = (
    "Radar screening, not a measurement of methane or water depth. Sentinel-1 (10 m, C-band) sees "
    "flooding and canopy growth through cloud; at its 6-12 day revisit it cannot confirm short AWD "
    "dry periods, and it does not separate irrigated from rainfed or deep-water rice on its own. "
    "Season dates are estimates to confirm against farmer records."
)


def run(items: List[Tuple[str, dict]], start: date, end: date, series: Optional[S1Series] = None) -> Dict[str, Dict[str, Any]]:
    fetch = series or gee_s1_series
    try:
        data = fetch(items, start, end)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Sentinel-1 series failed")
        return {pid: {"verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                      "result": {"summary": f"The radar series could not be read: {str(exc)[:200]}"}} for pid, _ in items}
    years = list(range(start.year, end.year + 1))
    return {pid: assess(data.get(pid) or [], years) for pid, _ in items}


def gee_s1_series(items: List[Tuple[str, dict]], start: date, end: date) -> Dict[str, List[Tuple[str, float, float]]]:
    """Mean VV and VH (dB) inside each field for every Sentinel-1 IW scene in the window."""
    import ee

    from esg_carbon.checks import _ensure_ee

    _ensure_ee()
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry(g), {"pid": pid}) for pid, g in items])
    col = (ee.ImageCollection("COPERNICUS/S1_GRD").filterBounds(fc)
           .filterDate(start.isoformat(), (end + timedelta(days=1)).isoformat())
           .filter(ee.Filter.eq("instrumentMode", "IW"))
           .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
           .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VH"))
           .select(["VV", "VH"]))

    def per_image(img):
        day = img.date().format("YYYY-MM-dd")
        return img.reduceRegions(collection=fc, reducer=ee.Reducer.mean(), scale=10).map(lambda f: f.set("date", day))

    feats = col.map(per_image).flatten().filter(ee.Filter.notNull(["VV", "VH"])).getInfo().get("features", [])
    acc: Dict[str, Dict[str, List[Tuple[float, float]]]] = {}
    for f in feats:
        p = f.get("properties", {})
        acc.setdefault(p["pid"], {}).setdefault(p["date"], []).append((p["VV"], p["VH"]))
    out: Dict[str, List[Tuple[str, float, float]]] = {}
    for pid, by_day in acc.items():
        out[pid] = sorted((d, sum(v for v, _ in xs) / len(xs), sum(h for _, h in xs) / len(xs)) for d, xs in by_day.items())
    return out
