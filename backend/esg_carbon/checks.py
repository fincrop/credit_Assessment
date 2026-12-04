"""Automatic per-parcel checks that turn into evidence items.

Each check returns a plain dict (verdict, risk, status, result, provenance, limitation);
``service.run_checks`` stores it as an ``EvidenceItem``. The deforestation check gets its
numbers from Earth Engine through ``ForestStats`` so tests (and other data sources later)
can supply them without a network call.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

ALGORITHM_VERSION = "esg-checks-1"

# ------------------------------------------------------------------ geolocation (EUDR Art. 9(1)(d))
POLYGON_REQUIRED_ABOVE_HA = 4.0


def _coords(geometry: dict) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []

    def walk(c):
        if isinstance(c, (list, tuple)) and len(c) >= 2 and all(isinstance(v, (int, float)) for v in c[:2]):
            out.append((float(c[0]), float(c[1])))
        elif isinstance(c, (list, tuple)):
            for x in c:
                walk(x)
    walk((geometry or {}).get("coordinates"))
    return out


def geolocation(parcel) -> Dict[str, Any]:
    """Is the plot's location good enough for a due-diligence statement?"""
    g = parcel.geometry or {}
    kind = g.get("type")
    area = float(parcel.area_ha or 0.0)
    pts = _coords(g)
    lgd = parcel.lgd.model_dump(exclude_none=True) if getattr(parcel, "lgd", None) else {}
    if not pts:
        verdict, risk, status = "missing", "high", "missing"
        summary = "No location recorded for this plot."
    elif kind == "Point" and area > POLYGON_REQUIRED_ABOVE_HA:
        verdict, risk, status = "needs_polygon", "high", "insufficient"
        summary = f"A point is recorded, but the plot is {area:.2f} ha: plots above 4 ha need a polygon."
    elif kind == "Point" and not parcel.boundary_confirmed:
        verdict, risk, status = "needs_polygon", "review", "insufficient"
        summary = "Only a pin is recorded and the boundary is not confirmed yet."
    else:
        verdict, risk, status = "complete", "low", "available_unreviewed"
        summary = f"{'Polygon' if kind != 'Point' else 'Point'} with {len(pts)} vertices, {area:.2f} ha."
    return {
        "check": "geolocation", "title": "Plot geolocation", "verdict": verdict, "risk": risk, "status": status,
        "result": {"summary": summary, "geometry_type": kind, "area_ha": round(area, 4), "vertices": len(pts),
                   # A stored float cannot show how precisely it was surveyed; the statement export
                   # writes every coordinate with six decimals, as Art. 9(1)(d) asks.
                   "export_decimals": 6, "country": "India", "region": lgd},
        "provenance": {"source": "Field Registry parcel geometry", "registered_from": parcel.source,
                       "boundary_confirmed": parcel.boundary_confirmed, "algorithm_version": ALGORITHM_VERSION},
        "limitation": "Checks the recorded geometry only; it does not prove the farmer farms this plot.",
    }


# ------------------------------------------------------------------ production period (EUDR Art. 9(1)(e))
def production_period(parcel, state=None) -> Dict[str, Any]:
    sow, harvest = parcel.declared_sowing, parcel.declared_harvest
    est = None
    if state is not None and getattr(state, "harvest_start", None):
        est = {"harvest_start": str(state.harvest_start), "harvest_end": str(state.harvest_end),
               "sowing_p50": str(state.sowing_p50) if state.sowing_p50 else None}
    if sow and harvest:
        verdict, risk, status = "declared", "low", "available_unreviewed"
        summary = f"Declared {sow:%d %b %Y} to {harvest:%d %b %Y}."
    elif sow or est:
        verdict, risk, status = "partial", "review", "insufficient"
        summary = "Only part of the production period is recorded" + (
            "; the satellite harvest window can fill the gap after review." if est else ".")
    else:
        verdict, risk, status = "missing", "high", "missing"
        summary = "No production period recorded."
    return {
        "check": "production_period", "title": "Production period", "verdict": verdict, "risk": risk,
        "status": status,
        "result": {"summary": summary, "declared_sowing": str(sow) if sow else None,
                   "declared_harvest": str(harvest) if harvest else None, "satellite_estimate": est},
        "provenance": {"source": "Declared dates on the Field Registry parcel"
                       + ("; Farm Monitoring season state" if est else ""), "algorithm_version": ALGORITHM_VERSION},
        "limitation": "Declared dates are the farmer's or client's statement; satellite windows are estimates.",
    }


# ------------------------------------------------------------------ deforestation-free (EUDR Art. 3(a), 2(13))
CUTOFF = date(2020, 12, 31)
FOREST_SHARE_MIN = 0.10      # screening: a plot with >= 10% forest-2020 area counts as forest at the cut-off
LOSS_MIN_HA = 0.05           # ... and loss is significant above 0.05 ha (about five 10 m pixels) ...
LOSS_SHARE_MIN = 0.02        # ... and 2% of the plot
SMALL_PLOT_HA = 0.5

# Newest version first; the check uses the first one Earth Engine has.
GFC2020_IDS = ("JRC/GFC2020/V3", "JRC/GFC2020/V2", "JRC/GFC2020/V1")
HANSEN_IDS = ("UMD/hansen/global_forest_change_2025_v1_13", "UMD/hansen/global_forest_change_2024_v1_12",
              "UMD/hansen/global_forest_change_2023_v1_11")

DEFORESTATION_LIMITATION = (
    "Screening evidence from global maps, not a legal determination. JRC Global Forest Cover 2020 (10 m) "
    "and Hansen Global Forest Change (30 m) can miss small forest patches, can map tree crops such as "
    "coffee, rubber or orchards as forest, and cannot see loss smaller than about one 30 m pixel. "
    "Flagged plots need a field check or a national or local forest map."
)

# ForestStats: [(parcel_id, geometry)] -> {parcel_id: {"plot_ha", "forest2020_ha", "loss_after_ha",
#   "loss_by_year": {year: ha}}, "_datasets": [...]}
ForestStats = Callable[[List[Tuple[str, dict]]], Dict[str, Any]]


def classify_forest(plot_ha: float, forest2020_ha: float, loss_after_ha: float) -> Tuple[str, str, str, str]:
    """(verdict, risk, status, summary) from the forest and loss areas inside a plot."""
    plot_ha = max(plot_ha, 1e-9)
    forest_share = forest2020_ha / plot_ha
    loss_share = loss_after_ha / plot_ha
    loss = loss_after_ha >= LOSS_MIN_HA and loss_share >= LOSS_SHARE_MIN
    if forest_share >= FOREST_SHARE_MIN and loss:
        return ("deforestation_signal", "high", "requires_field",
                f"{forest_share:.0%} of the plot was mapped as forest at the cut-off and {loss_after_ha:.2f} ha of "
                "tree-cover loss is mapped after it. A field check is needed.")
    if loss:
        return ("tree_loss_after_cutoff", "review", "requires_specialist",
                f"{loss_after_ha:.2f} ha of tree-cover loss after the cut-off on land not mapped as forest in 2020 "
                "(an orchard or plantation felling, or a map error). Needs a specialist look.")
    if forest_share >= FOREST_SHARE_MIN:
        return ("forest_at_cutoff", "review", "requires_field",
                f"{forest_share:.0%} of the plot was mapped as forest at the cut-off; no loss is mapped since. "
                "Confirm the crop was not established by clearing that forest (or is a tree crop mapped as forest).")
    return ("no_forest_at_cutoff", "low", "available_unreviewed",
            f"No forest mapped at the cut-off ({forest_share:.0%} of the plot) and no significant tree-cover loss "
            "after it.")


def deforestation(parcel_ids_geoms: List[Tuple[str, dict]], stats: Optional[ForestStats] = None) -> Dict[str, Dict[str, Any]]:
    """Deforestation-free screening for many plots in one Earth Engine request."""
    stats = stats or gee_forest_stats
    run_at = datetime.now(timezone.utc).isoformat()
    try:
        raw = stats(parcel_ids_geoms)
    except Exception as exc:  # noqa: BLE001 - every plot gets an honest "not assessed"
        logger.exception("forest statistics failed")
        return {pid: {
            "check": "deforestation_free", "title": "Deforestation-free since 31 Dec 2020",
            "verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
            "result": {"summary": f"The satellite check could not run: {str(exc)[:200]}"},
            "provenance": {"algorithm_version": ALGORITHM_VERSION, "run_at": run_at},
            "limitation": DEFORESTATION_LIMITATION} for pid, _ in parcel_ids_geoms}
    datasets = raw.get("_datasets") or []
    out = {}
    for pid, _geom in parcel_ids_geoms:
        s = raw.get(pid) or {}
        if not s or not s.get("plot_ha"):
            out[pid] = {"check": "deforestation_free", "title": "Deforestation-free since 31 Dec 2020",
                        "verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                        "result": {"summary": "No satellite statistics for this plot (geometry outside the maps?)."},
                        "provenance": {"datasets": datasets, "algorithm_version": ALGORITHM_VERSION, "run_at": run_at},
                        "limitation": DEFORESTATION_LIMITATION}
            continue
        plot_ha, forest_ha, loss_ha = float(s["plot_ha"]), float(s.get("forest2020_ha") or 0), float(s.get("loss_after_ha") or 0)
        verdict, risk, status, summary = classify_forest(plot_ha, forest_ha, loss_ha)
        if plot_ha < SMALL_PLOT_HA:
            summary += f" The plot is {plot_ha:.2f} ha, close to the maps' detail limit."
        out[pid] = {
            "check": "deforestation_free", "title": "Deforestation-free since 31 Dec 2020",
            "verdict": verdict, "risk": risk, "status": status,
            "result": {"summary": summary, "plot_ha": round(plot_ha, 4), "forest2020_ha": round(forest_ha, 4),
                       "forest2020_share": round(forest_ha / plot_ha, 4), "loss_after_cutoff_ha": round(loss_ha, 4),
                       "loss_by_year": s.get("loss_by_year") or {}, "cutoff": CUTOFF.isoformat()},
            "provenance": {"datasets": datasets,
                           "method": "Area of forest-2020 pixels and of tree-cover loss after 2020 inside the plot "
                                     "polygon (Earth Engine reduceRegions, pixel areas)",
                           "thresholds": {"forest_share_min": FOREST_SHARE_MIN, "loss_min_ha": LOSS_MIN_HA,
                                          "loss_share_min": LOSS_SHARE_MIN},
                           "algorithm_version": ALGORITHM_VERSION, "run_at": run_at},
            "limitation": DEFORESTATION_LIMITATION,
        }
    return out


# ------------------------------------------------------------------ Earth Engine
_EE_READY = False


def _ensure_ee() -> None:
    """Initialise Earth Engine with the same service account as the satellite collector."""
    global _EE_READY
    if _EE_READY:
        return
    from data_acquisition.satellite_collector import SatelliteDataCollector

    SatelliteDataCollector(verbose=False)            # raises when Earth Engine cannot start
    _EE_READY = True


def _first_asset(ids) -> Tuple[str, str]:
    """(asset id, asset type) of the first version Earth Engine has."""
    import ee

    for asset in ids:
        try:
            info = ee.data.getAsset(asset)
            return asset, str(info.get("type", "")).upper()
        except Exception:  # noqa: BLE001 - try the next version
            continue
    raise RuntimeError(f"none of {', '.join(ids)} is available in Earth Engine")


def _as_image(asset: str, kind: str):
    import ee

    return ee.ImageCollection(asset).mosaic() if "COLLECTION" in kind else ee.Image(asset)


def gee_forest_stats(parcel_ids_geoms: List[Tuple[str, dict]]) -> Dict[str, Any]:
    import ee

    _ensure_ee()
    gfc_id, gfc_kind = _first_asset(GFC2020_IDS)
    hansen_id, hansen_kind = _first_asset(HANSEN_IDS)
    forest = _as_image(gfc_id, gfc_kind).select(0).eq(1).unmask(0)
    hansen = _as_image(hansen_id, hansen_kind)
    lossyear = hansen.select("lossyear").unmask(0)
    after = lossyear.gt(CUTOFF.year - 2000)              # lossyear 21 = 2021
    area_ha = ee.Image.pixelArea().divide(10_000)
    img = ee.Image.cat([area_ha.rename("plot_ha"), area_ha.multiply(forest).rename("forest2020_ha"),
                        area_ha.multiply(after).rename("loss_after_ha")])
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry(g), {"pid": pid}) for pid, g in parcel_ids_geoms])
    sums = img.reduceRegions(collection=fc, reducer=ee.Reducer.sum(), scale=10).getInfo()
    years = lossyear.updateMask(after).reduceRegions(collection=fc, reducer=ee.Reducer.frequencyHistogram(),
                                                     scale=30).getInfo()
    pixel_ha = 0.09                                      # one 30 m Hansen pixel
    out: Dict[str, Any] = {"_datasets": [
        {"id": gfc_id, "name": "JRC Global Forest Cover 2020", "resolution_m": 10, "reference_date": "2020-12-31",
         "role": "forest at the cut-off (EU reference map)"},
        {"id": hansen_id, "name": "Hansen / UMD Global Forest Change", "resolution_m": 30,
         "role": "tree-cover loss by year after the cut-off"},
    ]}
    for f in sums.get("features", []):
        p = f.get("properties", {})
        out[p["pid"]] = {"plot_ha": p.get("plot_ha", 0), "forest2020_ha": p.get("forest2020_ha", 0),
                         "loss_after_ha": p.get("loss_after_ha", 0), "loss_by_year": {}}
    for f in years.get("features", []):
        p = f.get("properties", {})
        hist = p.get("histogram") or {}
        if p.get("pid") in out:
            out[p["pid"]]["loss_by_year"] = {str(2000 + int(float(k))): round(v * pixel_ha, 3)
                                             for k, v in hist.items() if float(k) > 0}
    return out
