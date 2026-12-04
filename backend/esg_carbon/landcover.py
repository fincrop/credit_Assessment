"""Land-use history and woody cover per plot (VM0051 condition 5; VM0047 exclusions and
census eligibility).

* ``land_history``: forest at the 2020 reference date (JRC GFC2020), tree cover in 2000
  (Hansen, at least 30% canopy) and tree-cover loss since the look-back start (Hansen
  lossyear). Answers "cleared of native ecosystems / managed forest in the last N years?"
  as screening evidence.
* ``woody_eligibility``: current tree and shrub cover share (ESA WorldCover 10 m), which
  decides census-based eligibility under VM0047 (< 10% pre-existing woody cover).

Both take their numbers from a provider (Earth Engine by default) so tests run offline.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple

from esg_carbon.checks import (ALGORITHM_VERSION, GFC2020_IDS, HANSEN_IDS, _as_image, _ensure_ee, _first_asset)

logger = logging.getLogger(__name__)

FOREST_SHARE = 0.10
LOSS_MIN_HA = 0.05
LOSS_SHARE = 0.02
WOODY_MAX = 0.10
WORLDCOVER_IDS = ("ESA/WorldCover/v200", "ESA/WorldCover/v100")

HISTORY_LIMITATION = (
    "Screening evidence from global maps (JRC forest cover 2020 at 10 m; Hansen tree cover 2000 and "
    "annual loss at 30 m). They do not show land-use designation (e.g. 'managed forest'), can map "
    "orchards and plantations as forest, and miss clearing smaller than about one 30 m pixel. "
    "Flagged plots need records, older imagery or a field check."
)
WOODY_LIMITATION = (
    "ESA WorldCover (10 m, 2021) tree and shrub classes. Scattered farm trees and young plantings "
    "can be under-mapped; a census or field count is the evidence of record for VM0047."
)

# HistoryStats: (items, since_year) -> {pid: {"plot_ha", "forest2020_ha", "treecover2000_ha",
#   "loss_since_ha", "loss_by_year"}, "_datasets": [...]}
HistoryStats = Callable[[List[Tuple[str, dict]], int], Dict[str, Any]]
# WoodyStats: items -> {pid: {"plot_ha", "tree_ha", "shrub_ha"}, "_datasets": [...]}
WoodyStats = Callable[[List[Tuple[str, dict]]], Dict[str, Any]]


def classify_history(s: Dict[str, float], since_year: int) -> Tuple[str, str, str, str]:
    plot = max(float(s.get("plot_ha") or 0), 1e-9)
    forest = max(float(s.get("forest2020_ha") or 0), float(s.get("treecover2000_ha") or 0)) / plot
    loss = float(s.get("loss_since_ha") or 0)
    lost = loss >= LOSS_MIN_HA and loss / plot >= LOSS_SHARE
    if lost:
        return ("clearing_in_lookback", "high", "requires_field",
                f"{loss:.2f} ha of tree-cover loss since {since_year} inside the plot: check whether native "
                "vegetation or forest was cleared.")
    if forest >= FOREST_SHARE:
        return ("forest_in_lookback", "review", "requires_specialist",
                f"{forest:.0%} of the plot was mapped as forest or dense tree cover (2000 / 2020) with no loss "
                f"mapped since {since_year}. Confirm the land use: an existing forest or orchard, not cleared land.")
    return ("no_clearing", "low", "available_unreviewed",
            f"No forest or dense tree cover mapped (2000 / 2020) and no tree-cover loss since {since_year}.")


def land_history(items: List[Tuple[str, dict]], since_year: int, stats: Optional[HistoryStats] = None) -> Dict[str, Dict[str, Any]]:
    try:
        raw = (stats or gee_history_stats)(items, since_year)
    except Exception as exc:  # noqa: BLE001
        logger.exception("land history failed")
        return {pid: _not_assessed("land_history", "Land-use history", str(exc), HISTORY_LIMITATION) for pid, _ in items}
    out = {}
    for pid, _ in items:
        s = raw.get(pid)
        if not s or not s.get("plot_ha"):
            out[pid] = _not_assessed("land_history", "Land-use history", "no statistics for this plot", HISTORY_LIMITATION)
            continue
        verdict, risk, status, summary = classify_history(s, since_year)
        out[pid] = {"check": "land_history", "title": f"Land-use history since {since_year}", "verdict": verdict,
                    "risk": risk, "status": status,
                    "result": {"summary": summary, "since_year": since_year,
                               **{k: round(float(v), 4) for k, v in s.items() if isinstance(v, (int, float))},
                               "loss_by_year": s.get("loss_by_year") or {}},
                    "provenance": {"datasets": raw.get("_datasets") or [], "algorithm_version": ALGORITHM_VERSION,
                                   "thresholds": {"forest_share": FOREST_SHARE, "loss_min_ha": LOSS_MIN_HA,
                                                  "loss_share": LOSS_SHARE}},
                    "limitation": HISTORY_LIMITATION}
    return out


def woody_eligibility(items: List[Tuple[str, dict]], stats: Optional[WoodyStats] = None) -> Dict[str, Dict[str, Any]]:
    try:
        raw = (stats or gee_woody_stats)(items)
    except Exception as exc:  # noqa: BLE001
        logger.exception("woody cover failed")
        return {pid: _not_assessed("woody_eligibility", "Pre-existing woody cover", str(exc), WOODY_LIMITATION) for pid, _ in items}
    out = {}
    for pid, _ in items:
        s = raw.get(pid)
        if not s or not s.get("plot_ha"):
            out[pid] = _not_assessed("woody_eligibility", "Pre-existing woody cover", "no statistics for this plot", WOODY_LIMITATION)
            continue
        plot = float(s["plot_ha"])
        woody = (float(s.get("tree_ha") or 0) + float(s.get("shrub_ha") or 0)) / plot
        if woody < WOODY_MAX:
            verdict, risk, status = "census_eligible", "low", "available_unreviewed"
            summary = (f"Woody cover {woody:.0%} (under 10%): census-based approach possible, with a zero baseline "
                       "where the land is under continuous cropping.")
        else:
            verdict, risk, status = "area_based_only", "review", "requires_specialist"
            summary = (f"Woody cover {woody:.0%} (10% or more): not eligible for the census-based approach; "
                       "the area-based approach applies if the plot was not managed forest in the last 10 years.")
        out[pid] = {"check": "woody_eligibility", "title": "Pre-existing woody cover", "verdict": verdict, "risk": risk,
                    "status": status,
                    "result": {"summary": summary, "woody_share": round(woody, 4), "plot_ha": round(plot, 4),
                               "tree_ha": round(float(s.get("tree_ha") or 0), 4), "shrub_ha": round(float(s.get("shrub_ha") or 0), 4)},
                    "provenance": {"datasets": raw.get("_datasets") or [], "algorithm_version": ALGORITHM_VERSION,
                                   "thresholds": {"woody_max": WOODY_MAX}},
                    "limitation": WOODY_LIMITATION}
    return out


def _not_assessed(check: str, title: str, why: str, limitation: str) -> Dict[str, Any]:
    return {"check": check, "title": title, "verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
            "result": {"summary": f"Could not be screened: {why[:200]}"},
            "provenance": {"algorithm_version": ALGORITHM_VERSION}, "limitation": limitation}


def default_since_year(start: Optional[date], lookback_years: int) -> int:
    return (start or date.today()).year - lookback_years


# ------------------------------------------------------------------ Earth Engine
def gee_history_stats(items: List[Tuple[str, dict]], since_year: int) -> Dict[str, Any]:
    import ee

    _ensure_ee()
    gfc_id, gfc_kind = _first_asset(GFC2020_IDS)
    h_id, h_kind = _first_asset(HANSEN_IDS)
    forest = _as_image(gfc_id, gfc_kind).select(0).eq(1).unmask(0)
    h = _as_image(h_id, h_kind)
    lossyear = h.select("lossyear").unmask(0)
    since = lossyear.gte(max(since_year - 2000, 1))
    tc = h.select("treecover2000").gte(30).unmask(0)
    area = ee.Image.pixelArea().divide(10_000)
    img = ee.Image.cat([area.rename("plot_ha"), area.multiply(forest).rename("forest2020_ha"),
                        area.multiply(tc).rename("treecover2000_ha"), area.multiply(since).rename("loss_since_ha")])
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry(g), {"pid": pid}) for pid, g in items])
    sums = img.reduceRegions(collection=fc, reducer=ee.Reducer.sum(), scale=10).getInfo()
    hist = lossyear.updateMask(since).reduceRegions(collection=fc, reducer=ee.Reducer.frequencyHistogram(), scale=30).getInfo()
    out: Dict[str, Any] = {"_datasets": [
        {"id": gfc_id, "name": "JRC Global Forest Cover 2020", "resolution_m": 10, "role": "forest in 2020"},
        {"id": h_id, "name": "Hansen / UMD Global Forest Change", "resolution_m": 30,
         "role": f"tree cover 2000 (>= 30%) and loss since {since_year}"}]}
    for f in sums.get("features", []):
        p = f["properties"]
        out[p["pid"]] = {k: p.get(k, 0) for k in ("plot_ha", "forest2020_ha", "treecover2000_ha", "loss_since_ha")}
        out[p["pid"]]["loss_by_year"] = {}
    for f in hist.get("features", []):
        p = f["properties"]
        if p.get("pid") in out:
            out[p["pid"]]["loss_by_year"] = {str(2000 + int(float(k))): round(v * 0.09, 3)
                                             for k, v in (p.get("histogram") or {}).items() if float(k) > 0}
    return out


def gee_woody_stats(items: List[Tuple[str, dict]]) -> Dict[str, Any]:
    import ee

    _ensure_ee()
    wc_id, wc_kind = _first_asset(WORLDCOVER_IDS)
    wc = _as_image(wc_id, wc_kind).select(0)
    area = ee.Image.pixelArea().divide(10_000)
    img = ee.Image.cat([area.rename("plot_ha"), area.multiply(wc.eq(10)).rename("tree_ha"),
                        area.multiply(wc.eq(20)).rename("shrub_ha")])
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry(g), {"pid": pid}) for pid, g in items])
    sums = img.reduceRegions(collection=fc, reducer=ee.Reducer.sum(), scale=10).getInfo()
    out: Dict[str, Any] = {"_datasets": [{"id": wc_id, "name": "ESA WorldCover", "resolution_m": 10,
                                          "role": "tree (10) and shrub (20) cover"}]}
    for f in sums.get("features", []):
        p = f["properties"]
        out[p["pid"]] = {k: p.get(k, 0) for k in ("plot_ha", "tree_ha", "shrub_ha")}
    return out
