"""Village soil water capacity from a soil map (S2, docs/deep-research-report-reviewed.md section 6.2).

Available water capacity (AWC) of the top 100 cm = field capacity minus wilting point, from
soil texture and organic matter with the Saxton & Rawls (2006) equations, on OpenLandMap
clay, sand and organic carbon (250 m, depths 0 / 10 / 30 / 60 / 100 cm). The village value is
the median over the village's cropland (ESA WorldCover class 40). It replaces the bucket's
default AWC (fi_knowledge site/water_balance.yaml) when it is sane; otherwise the default stays.

Why not HiHydroSoil: its available-water layer read about 0.20 m3/m3 at Rajkot, Beed and Hisar
alike (probe, Dec 2026); texture-based estimates separate black cotton soils from sandy loams.

Cached per village grid (soil.json), so it is fetched from Earth Engine once.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

RECIPE = "olm-texture-saxton-rawls-2006-v1"
DEPTHS_CM = (0, 10, 30, 60, 100)          # OpenLandMap point depths used for the 0-100 cm root zone
OLM = {
    "clay": "OpenLandMap/SOL/SOL_CLAY-WFRACTION_USDA-3A1A1A_M/v02",       # %
    "sand": "OpenLandMap/SOL/SOL_SAND-WFRACTION_USDA-3A1A1A_M/v02",       # %
    "oc": "OpenLandMap/SOL/SOL_ORGANIC-CARBON_USDA-6A1C_M/v02",           # stored x 5 g/kg
}
OM_PER_OC = 1.724                          # van Bemmelen factor: organic matter = 1.724 x organic carbon
AWC_SANE_MM = (40.0, 300.0)                # outside this range the soil-map value is not used
SOURCE = "OLM-TEXTURE+SAXTON-RAWLS-2006"


def saxton_rawls(sand_pct: float, clay_pct: float, om_pct: float) -> tuple[float, float]:
    """(wilting point, field capacity) in m3/m3 from sand %, clay % and organic matter %.

    Saxton & Rawls (2006) Table 1, equations 1 and 2 (1500 kPa and 33 kPa)."""
    s, c, om = sand_pct / 100.0, clay_pct / 100.0, om_pct
    t1500 = -0.024 * s + 0.487 * c + 0.006 * om + 0.005 * s * om - 0.013 * c * om + 0.068 * s * c + 0.031
    wp = t1500 + (0.14 * t1500 - 0.02)
    t33 = -0.251 * s + 0.195 * c + 0.011 * om + 0.006 * s * om - 0.027 * c * om + 0.452 * s * c + 0.299
    fc = t33 + (1.283 * t33 ** 2 - 0.374 * t33 - 0.015)
    return wp, fc


def om_pct_from_olm(oc_raw: float) -> float:
    """OpenLandMap organic carbon (stored x 5 g/kg) -> organic matter, %."""
    return oc_raw * 5.0 / 10.0 * OM_PER_OC


def awc_mm(profile: dict[int, dict[str, float]]) -> Optional[float]:
    """AWC of 0-100 cm (mm) from {depth_cm: {sand, clay, oc}} at DEPTHS_CM, trapezoid between depths."""
    if any(d not in profile for d in DEPTHS_CM):
        return None
    awc = {}
    for d in DEPTHS_CM:
        p = profile[d]
        if any(p.get(k) is None for k in ("sand", "clay", "oc")):
            return None
        wp, fc = saxton_rawls(p["sand"], p["clay"], om_pct_from_olm(p["oc"]))
        awc[d] = max(0.0, fc - wp)
    total = 0.0
    for a, b in zip(DEPTHS_CM[:-1], DEPTHS_CM[1:]):
        total += (awc[a] + awc[b]) / 2.0 * (b - a) * 10.0       # m3/m3 x cm x 10 = mm
    return round(total, 1)


def _profile_from_ee(ee, region) -> dict[int, dict[str, float]]:
    crop = ee.ImageCollection("ESA/WorldCover/v200").first().eq(40)
    bands = [f"b{d}" for d in DEPTHS_CM]
    stack = ee.Image.cat([ee.Image(OLM[k]).select(bands, [f"{k}_{b}" for b in bands]) for k in ("clay", "sand", "oc")])
    vals = stack.updateMask(crop).reduceRegion(ee.Reducer.median(), region, 250, maxPixels=1e8,
                                               bestEffort=True).getInfo() or {}
    if not any(v is not None for v in vals.values()):                 # no cropland pixel: use the whole box
        vals = stack.reduceRegion(ee.Reducer.median(), region, 250, maxPixels=1e8, bestEffort=True).getInfo() or {}
    return {d: {k: vals.get(f"{k}_b{d}") for k in ("clay", "sand", "oc")} for d in DEPTHS_CM}


def village_awc(grid, cache: Optional[Path] = None) -> Optional[dict]:
    """{awc_mm, source, recipe, profile} for the village grid, or None when unavailable / not sane."""
    path = (cache / "soil.json") if cache is not None else None
    if path is not None and path.is_file():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if doc.get("recipe") == RECIPE:
                return doc if doc.get("awc_mm") is not None else None
        except (OSError, json.JSONDecodeError):
            pass
    try:
        from src.raster.fetch import _ee

        ee = _ee()
        lon0, lat0, lon1, lat1 = grid.lonlat_bounds()
        profile = _profile_from_ee(ee, ee.Geometry.Rectangle([lon0, lat0, lon1, lat1]))
    except Exception as exc:  # noqa: BLE001 - a soil map is an improvement, never a requirement
        logger.warning("soil map skipped: %s", str(exc)[:200])
        return None
    value = awc_mm(profile)
    sane = value is not None and AWC_SANE_MM[0] <= value <= AWC_SANE_MM[1]
    doc = {"recipe": RECIPE, "awc_mm": value if sane else None, "raw_awc_mm": value, "source": SOURCE,
           "depth_cm": 100, "profile": {str(k): v for k, v in profile.items()}}
    if path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(doc), encoding="utf-8")
        except OSError:
            pass
    return doc if sane else None
