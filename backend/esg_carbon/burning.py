"""Crop-residue burning per field (VM0051: biomass burning in the baseline and the project).

Two independent signals:

* **Burn scar** (Sentinel-2, 10-20 m): the field's mean Normalized Burn Ratio
  NBR = (B8 - B12) / (B8 + B12) drops sharply between two clear looks (dNBR >= 0.15) to a
  low value (NBR < 0.10) while the field is bare or stubble (NDVI < 0.35): charred residue.
  Thresholds follow the usual dNBR severity bands (Key & Benson), lowered for thin straw.
* **Active fire** (NASA FIRMS, MODIS/VIIRS, about 1 km): a fire detection within 1 km of
  the field between those two looks (+-3 days).

A scar with a fire detection is reported as burning detected; a scar alone, or a fire alone,
as possible burning. Fire pixels are far larger than smallholder fields, so a detection
says a fire burned nearby, not necessarily on this field. Events are split into the
baseline (before the project start) and project years, which is what VM0051 needs: avoided
burning can only be credited where the baseline shows burning.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from esg_carbon.checks import ALGORITHM_VERSION, _ensure_ee

logger = logging.getLogger(__name__)

DNBR_MIN = 0.15
NBR_AFTER_MAX = 0.10
NDVI_AFTER_MAX = 0.35
MAX_PAIR_GAP_DAYS = 25
FIRE_RADIUS_M = 1000
FIRE_SLACK_DAYS = 3
MIN_CLEAR = 0.6
PRE_WINDOW_DAYS = 30          # the level before a drop: median of the looks in the previous 30 days
PRE_NBR_MIN = 0.05            # ... which must look like crop or residue, not bare soil or built-up land
PERSIST_DAYS = 15             # a scar stays until the field is tilled: the next look must still be low
CROP_NDVI_MIN = 0.40          # a field that never reaches this NDVI shows no crop: not screened
WATER_MNDWI = 0.0             # MNDWI above this after the drop: a flooded field (e.g. transplanting), not a scar

LIMITATION = (
    "Screening from Sentinel-2 burn scars (10-20 m, every 5 days when clear) and NASA FIRMS fire "
    "detections (about 1 km). Clouds can hide short-lived scars; ploughing or flooding can mimic a scar; "
    "a FIRMS detection near a small field may be a neighbour's fire. A farmer record or photo is the "
    "evidence of record for each season."
)

# Optical: (items, start, end) -> {pid: [(iso date, nbr, ndvi, clear_fraction, mndwi)]} (mndwi may be absent)
# Fires: (items, start, end) -> {pid: [iso date, ...]}
OpticalSeries = Callable[[List[Tuple[str, dict]], date, date], Dict[str, List[Tuple[str, float, float, float]]]]
FireDates = Callable[[List[Tuple[str, dict]], date, date], Dict[str, List[str]]]


def _d(s: str) -> date:
    return date.fromisoformat(s[:10])


def detect(series: List[Tuple[str, float, float, float]], fires: List[str], start: date) -> Dict[str, Any]:
    rows = [tuple(r) + (None,) * (5 - len(r)) for r in series]
    max_ndvi = max((r[2] for r in rows if r[2] is not None), default=None)
    clear = sorted((_d(d), nbr, ndvi, mndwi) for d, nbr, ndvi, cf, mndwi in rows
                   if nbr is not None and ndvi is not None and (cf is None or cf >= MIN_CLEAR))
    water_skipped = 0
    last_water = None
    fire_days = sorted({_d(f) for f in fires})
    events = []
    for i in range(1, len(clear)):
        d1, n1, v1, w1 = clear[i]
        if n1 >= NBR_AFTER_MAX or v1 >= NDVI_AFTER_MAX:
            continue
        pre = [c[1] for c in clear[max(0, i - 3):i] if (d1 - c[0]).days <= PRE_WINDOW_DAYS]
        if not pre or (d1 - clear[i - 1][0]).days > MAX_PAIR_GAP_DAYS:
            continue
        pre_level = sorted(pre)[len(pre) // 2]
        if pre_level < PRE_NBR_MIN or pre_level - n1 < DNBR_MIN:
            continue
        if events and _d(events[-1]["between"][1]) >= clear[i - 1][0]:
            continue                        # the same scar seen again on the next look
        if w1 is not None and w1 > WATER_MNDWI:
            if last_water != clear[i - 1][0]:
                water_skipped += 1          # standing water also lowers NBR: flooding, not burning
            last_water = d1                 # one flooded spell counts once
            continue
        d0 = clear[i - 1][0]
        lo, hi = d0 - timedelta(days=FIRE_SLACK_DAYS), d1 + timedelta(days=FIRE_SLACK_DAYS)
        fire = [f.isoformat() for f in fire_days if lo <= f <= hi]
        nxt = clear[i + 1] if i + 1 < len(clear) else None
        persists = bool(nxt and (nxt[0] - d1).days <= PERSIST_DAYS and nxt[1] < NBR_AFTER_MAX + 0.05)
        if not (persists or fire):
            continue                        # a one-look dip: noise, cloud edge or a wet day
        events.append({"between": [d0.isoformat(), d1.isoformat()], "dnbr": round(pre_level - n1, 3),
                       "nbr_after": round(n1, 3), "ndvi_after": round(v1, 3), "fire_detections": fire,
                       "persists": persists, "confirmed": bool(fire),
                       "period": "baseline" if d1 < start else "project"})
    used = {f for e in events for f in e["fire_detections"]}
    fire_only = [f.isoformat() for f in fire_days if f.isoformat() not in used]
    by_year: Dict[str, Dict[str, int]] = {}
    for e in events:
        y = by_year.setdefault(e["between"][1][:4], {"scars": 0, "confirmed": 0})
        y["scars"] += 1
        y["confirmed"] += int(e["confirmed"])
    gaps = [(b[0] - a[0]).days for a, b in zip(clear, clear[1:])]
    return {"events": events, "fire_only": fire_only, "by_year": by_year, "clear_looks": len(clear),
            "flooding_drops_ignored": water_skipped, "max_ndvi": round(max_ndvi, 3) if max_ndvi is not None else None,
            "median_gap_days": sorted(gaps)[len(gaps) // 2] if gaps else None,
            "baseline_events": sum(1 for e in events if e["period"] == "baseline"),
            "project_events": sum(1 for e in events if e["period"] == "project")}


def assess(series, fires, start: date) -> Dict[str, Any]:
    r = detect(series, fires, start)
    if r["clear_looks"] < 8:
        return {"verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                "result": {**r, "summary": f"Only {r['clear_looks']} clear Sentinel-2 looks; too few to screen for burning."}}
    if r["max_ndvi"] is not None and r["max_ndvi"] < CROP_NDVI_MIN:
        return {"verdict": "no_crop_seen", "risk": "unknown", "status": "requires_field",
                "result": {**r, "summary": f"The field never shows a crop canopy (highest NDVI {r['max_ndvi']}): "
                                           "check the boundary before screening it for burning."}}
    confirmed = [e for e in r["events"] if e["confirmed"]]
    proj_conf = [e for e in confirmed if e["period"] == "project"]
    parts = []
    if r["events"]:
        parts.append(f"{len(r['events'])} burn scar(s) ({len(confirmed)} with a fire detection): "
                     f"{r['baseline_events']} before the project start, {r['project_events']} after")
    if r["fire_only"]:
        parts.append(f"{len(r['fire_only'])} fire detection(s) within 1 km without a scar on this field")
    if proj_conf:
        verdict, risk, status = "burning_detected", "high", "requires_field"
    elif r["events"] or r["fire_only"]:
        verdict, risk, status = "possible_burning", "review", "requires_field"
    else:
        verdict, risk, status = "no_burning_seen", "low", "available_unreviewed"
        parts.append("no burn scar or nearby fire detection")
    summary = "; ".join(parts) + f". {r['clear_looks']} clear looks, median {r['median_gap_days']} days apart."
    return {"verdict": verdict, "risk": risk, "status": status, "result": {**r, "summary": summary[0].upper() + summary[1:]}}


def run(items: List[Tuple[str, dict]], begin: date, end: date, start: date,
        optical: Optional[OpticalSeries] = None, fires: Optional[FireDates] = None) -> Dict[str, Dict[str, Any]]:
    try:
        series = (optical or gee_nbr_series)(items, begin, end)
        fire = (fires or gee_fire_dates)(items, begin, end)
    except Exception as exc:  # noqa: BLE001
        logger.exception("burning screen failed")
        return {pid: {"verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                      "result": {"summary": f"The burn screen could not run: {str(exc)[:200]}"}} for pid, _ in items}
    return {pid: assess(series.get(pid) or [], fire.get(pid) or [], start) for pid, _ in items}


# ------------------------------------------------------------------ Earth Engine
def gee_nbr_series(items: List[Tuple[str, dict]], begin: date, end: date) -> Dict[str, List[Tuple[str, float, float, float]]]:
    import ee

    _ensure_ee()
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry(g), {"pid": pid}) for pid, g in items])

    def prep(img):
        scl = img.select("SCL")
        ok = scl.eq(4).Or(scl.eq(5)).Or(scl.eq(6)).Or(scl.eq(7))      # vegetation, bare, water, unclassified
        nbr = img.normalizedDifference(["B8", "B12"]).rename("nbr")
        ndvi = img.normalizedDifference(["B8", "B4"]).rename("ndvi")
        mndwi = img.normalizedDifference(["B3", "B11"]).rename("mndwi")
        return ee.Image.cat([nbr.updateMask(ok), ndvi.updateMask(ok), mndwi.updateMask(ok),
                             ok.rename("clear")]).copyProperties(img, ["system:time_start"])

    col = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(fc)
           .filterDate(begin.isoformat(), (end + timedelta(days=1)).isoformat())
           .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 70)).map(prep))

    def per_image(img):
        day = img.date().format("YYYY-MM-dd")
        return img.reduceRegions(collection=fc, reducer=ee.Reducer.mean(), scale=20).map(lambda f: f.set("date", day))

    feats = col.map(per_image).flatten().filter(ee.Filter.notNull(["nbr", "ndvi"])).getInfo().get("features", [])
    acc: Dict[str, Dict[str, List[Tuple[float, float, float]]]] = {}
    for f in feats:
        p = f["properties"]
        acc.setdefault(p["pid"], {}).setdefault(p["date"], []).append(
            (p["nbr"], p["ndvi"], p.get("clear", 1.0), p.get("mndwi")))
    out: Dict[str, List[Tuple[str, float, float, float, Optional[float]]]] = {}
    for pid, by in acc.items():
        rows = []
        for d, xs in by.items():          # two tiles on one day: keep the clearer look
            best = max(xs, key=lambda x: x[2] or 0)
            rows.append((d, best[0], best[1], best[2], best[3]))
        out[pid] = sorted(rows)
    return out


def gee_fire_dates(items: List[Tuple[str, dict]], begin: date, end: date) -> Dict[str, List[str]]:
    import ee

    _ensure_ee()
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry(g).buffer(FIRE_RADIUS_M), {"pid": pid}) for pid, g in items])
    col = (ee.ImageCollection("FIRMS").filterBounds(fc)
           .filterDate(begin.isoformat(), (end + timedelta(days=1)).isoformat()).select("T21"))

    def per_image(img):
        day = img.date().format("YYYY-MM-dd")
        return img.reduceRegions(collection=fc, reducer=ee.Reducer.max(), scale=1000).map(lambda f: f.set("date", day))

    feats = col.map(per_image).flatten().filter(ee.Filter.notNull(["max"])).getInfo().get("features", [])
    out: Dict[str, List[str]] = {}
    for f in feats:
        p = f["properties"]
        out.setdefault(p["pid"], []).append(p["date"])
    return {pid: sorted(set(v)) for pid, v in out.items()}
