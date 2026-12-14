"""Raster engine -> shared boundary check (S18, docs/deep-research-report-reviewed.md section 6.6).

The science lives in ``fi_core.boundary`` (shared by Farm Monitoring, Classification & Monitoring
and ESG). This adapter only cuts, per field, a window of the village's Sentinel-2 NDVI stack that
the engine already holds (no extra Earth Engine call), builds the inside and ring masks, calls the
check, and turns its masks into GeoJSON (lon / lat): the suggested line and the pixel groups.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

GROUP_CLASSES = {1: "main", 2: "second_sowing", 3: "other_crop", 0: "non_crop", 5: "adjoining_same_crop"}


def _owner(grid, masks: dict) -> np.ndarray:
    """Field index (1..n) of every pixel any field's line touches; 0 = no field."""
    own = np.zeros(grid.shape, np.int32)
    for i, m in enumerate(masks.values(), 1):
        if m.full_rows.size:
            own[m.full_rows, m.full_cols] = np.where(own[m.full_rows, m.full_cols] == 0, i,
                                                     own[m.full_rows, m.full_cols])
    return own


def _vectorize(mask: np.ndarray, grid, r0: int, c0: int) -> Optional[dict]:
    """GeoJSON (EPSG:4326) of a window mask, or None when empty."""
    if mask is None or not mask.any():
        return None
    from pyproj import Transformer
    from rasterio.features import shapes
    from rasterio.transform import from_origin
    from shapely.geometry import mapping, shape
    from shapely.ops import transform as shp_transform, unary_union

    tr = from_origin(grid.x0 + c0 * grid.res, grid.y0 - r0 * grid.res, grid.res, grid.res)
    polys = [shape(g) for g, v in shapes(mask.astype(np.uint8), mask=mask, transform=tr) if v == 1]
    if not polys:
        return None
    geom = unary_union(polys)
    to_ll = Transformer.from_crs(grid.crs, "EPSG:4326", always_xy=True).transform
    return mapping(shp_transform(to_ll, geom))


def _pixel_class(m) -> str:
    if m.n_interior < 8:
        return "village_context"
    return "field_map" if m.n_interior >= 30 else "field_scalar"


def check_fields(grid, masks: dict, s2_dates: list[date], s2_ndvi: Optional[np.ndarray], recs: dict,
                 as_of: date) -> dict[str, dict]:
    """field_id -> boundary check record (summary, suggested GeoJSON, pixel-group GeoJSON)."""
    from fi_core import boundary as bc

    out: dict[str, dict] = {}
    if s2_ndvi is None or not len(s2_dates):
        return {fid: {"status": "insufficient_data", "reason": "No Sentinel-2 looks in this run.",
                      "method_version": bc.METHOD_VERSION} for fid in masks}
    p = bc.params()
    pad = int(p["ring_pixels"]) + int(max(p["shift_pixels"])) + 1
    own = _owner(grid, masks)
    from scipy import ndimage

    for i, (fid, m) in enumerate(masks.items(), 1):
        rec = recs.get(fid) or {}
        try:
            if not m.full_rows.size:
                continue
            r0 = max(0, int(m.full_rows.min()) - pad)
            r1 = min(grid.height, int(m.full_rows.max()) + pad + 1)
            c0 = max(0, int(m.full_cols.min()) - pad)
            c1 = min(grid.width, int(m.full_cols.max()) + pad + 1)
            touched = m.full[r0:r1, c0:c1]
            inside = m.inner[r0:r1, c0:c1]
            if inside.sum() < 8:
                inside = touched
            # Pixels the line crosses are part crop, part neighbour: they belong to neither side. The
            # ring starts beyond every pixel this line (or any other field's line) touches, so a correct
            # field's own edge band never reads as "the crop continues outside".
            ring = ndimage.binary_dilation(touched, structure=np.ones((3, 3)), iterations=int(p["ring_pixels"]))
            ring &= ~touched & (own[r0:r1, c0:c1] == 0)
            sow = (rec.get("sowing") or {}).get("date")
            sow_d = date.fromisoformat(sow) if isinstance(sow, str) else sow
            disputed = "phenology_disagrees_with_class" in (rec.get("qa_flags") or [])
            res = bc.check(list(s2_dates), s2_ndvi[:, r0:r1, c0:c1], inside, ring, as_of=as_of, sowing=sow_d,
                           pixel_class=_pixel_class(m), crop_disputed=disputed)
            item = res.summary()
            item["pixel_class"] = _pixel_class(m)
            item["suggested_geometry"] = _vectorize(res.suggested, grid, r0, c0) if res.suggested is not None else None
            if res.shift_px:
                item["shift_m"] = [res.shift_px[0] * grid.res, res.shift_px[1] * grid.res]   # (south, east) metres
            if res.labels is not None:
                feats = []
                for cls, name in GROUP_CLASSES.items():
                    g = _vectorize(res.labels == cls, grid, r0, c0)
                    if g is not None:
                        feats.append({"type": "Feature", "properties": {"group": name}, "geometry": g})
                item["groups"] = {"type": "FeatureCollection", "features": feats}
            out[fid] = item
        except Exception as exc:  # noqa: BLE001 - one field's check must never stop the run
            logger.warning("boundary check failed for %s: %s", fid, exc)
            out[fid] = {"status": "insufficient_data", "reason": f"check failed: {str(exc)[:120]}",
                        "method_version": bc.METHOD_VERSION}
    return out
