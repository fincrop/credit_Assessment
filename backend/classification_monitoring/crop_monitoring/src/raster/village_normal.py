"""Village multi-year normal (plan §5.5): is the whole village below its usual season?

Cohort stress compares a field with its neighbours, so a drought that hits
every field equally is invisible to it. This compares the village's current
cropland NDVI curve with the 2019-2025 curves of the same cropland, each year
aligned on its own monsoon onset so an early or late monsoon is not mistaken
for a good or bad crop.

Cropland: ESA WorldCover v200 class 40. Dynamic World is not used: on the
Dhaswadi tile its monsoon label called 63% of cropland "trees".
Per year: Sentinel-2 L2A with Cloud Score+ >= 0.6, 10-day median NDVI, median
over cropland pixels in the village box. Onset from CHIRPS with the same rule
as sowing.monsoon_onset. All reductions run server-side; only the series come
back.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Optional

import numpy as np

from src.raster.grid import Grid
from src.raster.sowing import monsoon_onset

logger = logging.getLogger(__name__)

BIN_DAYS = 10
OFFSETS = list(range(-30, 151, BIN_DAYS))      # days relative to onset
BELOW_RUN = 2                                  # consecutive bins below P25
NORMAL_YEARS = 7                               # past seasons in the normal, counted back from the run year

# Rabi (S4): winter crops are sown on residual moisture or irrigation, not on the monsoon,
# so each year is aligned on the season's sowing-window start (from the crops' packs).
RABI_START = (9, 15)                           # first bin: mid-September of the sowing year
RABI_BINS = 23                                 # 10-day bins to early May of the next year
RABI_OFFSETS = list(range(-30, 181, BIN_DAYS))  # days relative to the sowing-window start


def past_years(run_year: Optional[int]) -> range:
    """The NORMAL_YEARS seasons before the run year (2019-2025 for a 2026 run)."""
    return range(run_year - NORMAL_YEARS, run_year) if run_year else range(2019, 2026)


def rabi_anchor(year: int, sow_month: int) -> date:
    """Start of the rabi sowing window for the season sown in ``year`` (Jan-Jul months fall in year + 1)."""
    return date(year if sow_month >= 8 else year + 1, sow_month, 1)


def _year_series(ee, region, year: int, season: str = "kharif") -> tuple[dict[date, float], dict[date, float]]:
    rabi = season == "rabi"
    first = date(year, *RABI_START) if rabi else date(year, 5, 1)
    last = date(year + 1, 5, 1) if rabi else date(year, 12, 1)
    s2 = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(region)
          .filterDate(first.isoformat(), last.isoformat())
          .linkCollection(ee.ImageCollection("GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED"), ["cs_cdf"]))
    crop = ee.ImageCollection("ESA/WorldCover/v200").first().eq(40)

    def ndvi(img):
        return (img.normalizedDifference(["B8", "B4"]).rename("ndvi")
                .updateMask(img.select("cs_cdf").gte(0.6)).updateMask(crop))

    starts = [first + timedelta(days=BIN_DAYS * k) for k in range(RABI_BINS if rabi else 21)]

    def one(d0):
        d0 = ee.Date(d0)
        comp = s2.filterDate(d0, d0.advance(BIN_DAYS, "day")).map(ndvi).median()
        v = comp.reduceRegion(ee.Reducer.median(), region, 20, maxPixels=1e8, bestEffort=True).get("ndvi")
        return ee.Feature(None, {"d": d0.format("YYYY-MM-dd"), "v": v})

    fc = ee.FeatureCollection([one(d.isoformat()) for d in starts]).getInfo()
    ndvi_by = {}
    for f in fc.get("features", []):
        p = f.get("properties") or {}
        if p.get("v") is not None:
            ndvi_by[date.fromisoformat(p["d"])] = float(p["v"])
    if rabi:
        return ndvi_by, {}            # rabi alignment uses the sowing window, not monsoon onset

    rain = (ee.ImageCollection("UCSB-CHG/CHIRPS/DAILY").filterDate(f"{year}-05-15", f"{year}-09-01")
            .map(lambda img: ee.Feature(None, {
                "d": img.date().format("YYYY-MM-dd"),
                "r": img.reduceRegion(ee.Reducer.mean(), region, 5000).get("precipitation")})))
    rain_by = {}
    for f in ee.FeatureCollection(rain).getInfo().get("features", []):
        p = f.get("properties") or {}
        if p.get("r") is not None:
            rain_by[date.fromisoformat(p["d"])] = float(p["r"])
    return ndvi_by, rain_by


def _aligned(ndvi_by: dict[date, float], onset: Optional[date], offsets: list = OFFSETS) -> np.ndarray:
    out = np.full(len(offsets), np.nan)
    if onset is None or not ndvi_by:
        return out
    days = sorted(ndvi_by)
    x = np.array([(d - onset).days + BIN_DAYS / 2 for d in days], float)
    y = np.array([ndvi_by[d] for d in days], float)
    for i, off in enumerate(offsets):
        near = np.abs(x - off) <= BIN_DAYS
        if near.any():
            out[i] = float(np.median(y[near]))
    return out


def compute(grid: Grid, current_curve: dict[date, float], current_onset: Optional[date],
            years=None, rule=None, season: str = "kharif", rabi_sow_month: Optional[int] = None,
            run_year: Optional[int] = None) -> dict:
    """Normal across past years vs the current village curve.

    Kharif: each year aligned on its monsoon onset; `rule` is the run's onset rule
    (sowing.OnsetRule), so past years are aligned like the current one.
    Rabi (S4): each year aligned on its sowing-window start (``rabi_sow_month``, from the
    crops' packs); ``current_onset`` is then that anchor for the current season.
    Years: ``years`` if given, else the NORMAL_YEARS seasons before ``run_year``."""
    from src.raster.fetch import _ee

    if years is None:
        years = past_years(run_year)
    rabi = season == "rabi" and rabi_sow_month is not None
    offsets = RABI_OFFSETS if rabi else OFFSETS
    ee = _ee()
    lon0, lat0, lon1, lat1 = grid.lonlat_bounds()
    region = ee.Geometry.Rectangle([lon0, lat0, lon1, lat1])
    past = []
    onsets = {}
    for y in years:
        try:
            nd, rain = _year_series(ee, region, y, "rabi" if rabi else "kharif")
        except Exception as exc:  # noqa: BLE001
            logger.warning("village normal %s skipped: %s", y, str(exc)[:200])
            continue
        on = rabi_anchor(y, rabi_sow_month) if rabi else monsoon_onset(rain, y, rule).date
        onsets[y] = on.isoformat() if on else None
        past.append(_aligned(nd, on, offsets))
    if len(past) < 3:
        return {"status": "unavailable", "reason": f"only {len(past)} past seasons", "onsets": onsets}
    mat = np.vstack(past)
    with np.errstate(all="ignore"):
        med = np.nanmedian(mat, axis=0)
        p25 = np.nanpercentile(mat, 25, axis=0)
        p75 = np.nanpercentile(mat, 75, axis=0)
        lo = np.nanmin(mat, axis=0)
        hi = np.nanmax(mat, axis=0)
    cur = _aligned(current_curve, current_onset, offsets)
    below = np.isfinite(cur) & np.isfinite(p25) & (cur < p25)
    run = longest = 0
    for b in below:
        run = run + 1 if b else 0
        longest = max(longest, run)
    seen = np.isfinite(cur)
    status = "below_normal" if longest >= BELOW_RUN else ("near_normal" if seen.any() else "unavailable")
    r = lambda a: [None if not np.isfinite(v) else round(float(v), 3) for v in a]  # noqa: E731
    out = {
        "status": status, "offsets_days": offsets, "current": r(cur), "normal_median": r(med),
        "normal_p25": r(p25), "normal_p75": r(p75), "normal_min": r(lo), "normal_max": r(hi),
        "years": sorted(onsets), "onsets": onsets,
        "longest_below_p25_bins": int(longest),
        "note": "Village cropland NDVI vs the same cropland in past seasons, aligned on each year's "
                "monsoon onset. Village-level only.",
    }
    if rabi:
        out.update({
            "alignment": "sowing_window", "anchor": current_onset.isoformat() if current_onset else None,
            "note": "Village cropland NDVI vs the same cropland in past rabi seasons, aligned on each "
                    "season's sowing-window start (the crops' packs). Village-level only.",
        })
    return out
