"""Stocking index (SI) time series per project plot (VM0047 Appendix 1).

SI must be a remote-sensing metric correlated with above-ground carbon, read every year in
the same low-cloud, low-phenology window. Here: the median NDVI of the plot from Landsat
5/7/8/9 Collection 2 surface reflectance (cloud and shadow masked) in a fixed dry-season
window, from t = -10 to now. The pre-project trend (t = -10 .. 0) and the trend since the
start are reported; the performance benchmark itself needs matched control plots
(``calc.performance_benchmark``), which is the next step.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple

from esg_carbon.calc import wls_slope
from esg_carbon.checks import ALGORITHM_VERSION, _ensure_ee

logger = logging.getLogger(__name__)

WINDOW_MONTHS = (1, 4)        # January to April: post-monsoon dry season, low cloud over most of India
HISTORY_YEARS = 10
MIN_YEARS = 3

LIMITATION = (
    "NDVI from Landsat (30 m) in a fixed January-April window, as the stocking index. NDVI saturates "
    "in dense canopies and responds to crops and weeds as well as trees; it shows relative change only "
    "and never a carbon stock. The VM0047 benchmark also needs matched control plots."
)

# AnnualIndex: (items, years, months) -> {pid: {year: value}}, plus "_datasets"
AnnualIndex = Callable[[List[Tuple[str, dict]], List[int], Tuple[int, int]], Dict[str, Any]]


def assess(series: Dict[str, float], start_year: int) -> Dict[str, Any]:
    pts = sorted((int(y), float(v)) for y, v in series.items() if v is not None)
    if len(pts) < MIN_YEARS:
        return {"verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                "result": {"summary": f"Only {len(pts)} cloud-free annual values; at least {MIN_YEARS} are needed.",
                           "series": {str(y): round(v, 4) for y, v in pts}}}
    pre = [(y - start_year, v) for y, v in pts if y <= start_year]
    post = [(y - start_year, v) for y, v in pts if y >= start_year]
    pre_fit = wls_slope([t for t, _ in pre], [v for _, v in pre]) if len(pre) >= 3 else None
    post_fit = wls_slope([t for t, _ in post], [v for _, v in post]) if len(post) >= 3 else None
    years_needed = {"t-10..-8": any(-10 <= y - start_year <= -8 for y, _ in pts),
                    "t-8..-1": any(-8 <= y - start_year <= -1 for y, _ in pts),
                    "t0": any(y == start_year for y, _ in pts)}
    complete = all(years_needed.values())
    summary = (f"Stocking index for {len(pts)} years"
               + (f"; pre-project trend {pre_fit['slope']:+.4f} per year" if pre_fit else "")
               + (f"; since the start {post_fit['slope']:+.4f} per year" if post_fit else "")
               + ("." if complete else "; missing a required historic time point (t-10..-8, t-8..-1 or t0)."))
    return {"verdict": "si_series_ready" if complete else "si_series_partial",
            "risk": "low" if complete else "review",
            "status": "available_unreviewed" if complete else "insufficient",
            "result": {"summary": summary, "series": {str(y): round(v, 4) for y, v in pts}, "start_year": start_year,
                       "pre_project_slope": pre_fit, "post_start_slope": post_fit, "historic_points": years_needed,
                       "window_months": list(WINDOW_MONTHS), "metric": "Landsat NDVI (median, dry season)",
                       "control_plots": "not selected yet: the performance benchmark is computed once they are"}}


def run(items: List[Tuple[str, dict]], start_year: int, index: Optional[AnnualIndex] = None) -> Dict[str, Dict[str, Any]]:
    years = list(range(start_year - HISTORY_YEARS, date.today().year + 1))
    try:
        raw = (index or gee_annual_ndvi)(items, years, WINDOW_MONTHS)
    except Exception as exc:  # noqa: BLE001
        logger.exception("stocking index failed")
        return {pid: {"check": "stocking_index", "title": "Stocking index series", "verdict": "not_assessed",
                      "risk": "unknown", "status": "not_assessed",
                      "result": {"summary": f"The Landsat series could not be read: {str(exc)[:200]}"},
                      "provenance": {"algorithm_version": ALGORITHM_VERSION}, "limitation": LIMITATION} for pid, _ in items}
    out = {}
    for pid, _ in items:
        res = assess(raw.get(pid) or {}, start_year)
        out[pid] = {"check": "stocking_index", "title": "Stocking index series (t-10 to now)", **res,
                    "provenance": {"datasets": raw.get("_datasets") or [], "algorithm_version": ALGORITHM_VERSION},
                    "limitation": LIMITATION}
    return out


DATASET = {"id": "LANDSAT/LT05|LE07|LC08|LC09/C02/T1_L2", "name": "Landsat Collection 2 surface reflectance",
           "resolution_m": 30}


def landsat_ndvi_collection(months: Tuple[int, int]):
    """Cloud- and shadow-masked NDVI from Landsat 5, 7, 8 and 9 (Collection 2, level 2), in the month window."""
    import ee

    def prep(col_id: str, nir: str, red: str):
        def f(img):
            qa = img.select("QA_PIXEL")
            clear = qa.bitwiseAnd(1 << 3).eq(0).And(qa.bitwiseAnd(1 << 4).eq(0))
            sr = img.select([nir, red]).multiply(0.0000275).add(-0.2)
            return sr.normalizedDifference([nir, red]).rename("ndvi").updateMask(clear).copyProperties(img, ["system:time_start"])
        return ee.ImageCollection(col_id).map(f)

    col = (prep("LANDSAT/LT05/C02/T1_L2", "SR_B4", "SR_B3").merge(prep("LANDSAT/LE07/C02/T1_L2", "SR_B4", "SR_B3"))
           .merge(prep("LANDSAT/LC08/C02/T1_L2", "SR_B5", "SR_B4")).merge(prep("LANDSAT/LC09/C02/T1_L2", "SR_B5", "SR_B4")))
    return col.filter(ee.Filter.calendarRange(months[0], months[1], "month"))


def ndvi_stack(region, years: List[int], months: Tuple[int, int]):
    """One band per year (``y2014`` ...): the median NDVI of that year's window; masked where no scene."""
    import ee

    col = landsat_ndvi_collection(months).filterBounds(region)
    bands = []
    for y in years:
        yearly = col.filter(ee.Filter.calendarRange(y, y, "year"))
        comp = ee.Image(ee.Algorithms.If(yearly.size().gt(0), yearly.median(),
                                         ee.Image.constant(0).rename("ndvi").updateMask(0)))
        bands.append(comp.rename(f"y{y}"))
    return ee.Image.cat(bands)


def gee_annual_ndvi(items: List[Tuple[str, dict]], years: List[int], months: Tuple[int, int]) -> Dict[str, Any]:
    import ee

    _ensure_ee()
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry(g), {"pid": pid}) for pid, g in items])
    stack = ndvi_stack(fc.geometry(), years, months)
    feats = stack.reduceRegions(collection=fc, reducer=ee.Reducer.mean(), scale=30).getInfo().get("features", [])
    out: Dict[str, Any] = {"_datasets": [{**DATASET, "role": f"annual median NDVI, months {months[0]}-{months[1]}"}]}
    for f in feats:
        p = f.get("properties", {})
        out[p["pid"]] = {str(y): p[f"y{y}"] for y in years if p.get(f"y{y}") is not None}
    return out
