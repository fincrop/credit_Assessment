"""The footprint a parcel's satellite statistics are reduced over (defect D1).

Reductions used to run over the parcel's bounding box. On small, irregular
plots (Saurashtra holdings are 0.4-0.8 ha) the box pulls in neighbouring fields,
so the "parcel" NDVI was partly someone else's crop. This returns the polygon
itself, inset by half a Sentinel-2 pixel so edge pixels that mostly cover a
neighbour drop out. If the inset would leave too few pixels, the un-inset
polygon is used, which is still far tighter than the box.

Pure shapely/pyproj (no Earth Engine), so it is tested without GEE.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional, Tuple

from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.ops import transform, unary_union

PIXEL_M2 = 100.0                      # one 10 m Sentinel-2 pixel


def _polygonal(geom: Any):
    """Polygon parts only (make_valid can return a GeometryCollection with lines)."""
    if isinstance(geom, dict):
        geom = shape(geom.get("geometry") if geom.get("type") == "Feature" else geom)
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom
    parts = [g for g in getattr(geom, "geoms", []) if isinstance(g, (Polygon, MultiPolygon))]
    return unary_union(parts) if parts else None


def _utm_epsg(lon: float, lat: float) -> int:
    zone = int((lon + 180.0) // 6.0) + 1
    return (32600 if lat >= 0 else 32700) + zone


def reduction_footprint(
    geometry: Any,
    inset_m: float = 5.0,
    min_pixels: int = 8,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """(GeoJSON geometry in EPSG:4326, info). Geometry is None when nothing polygonal is left."""
    from pyproj import Transformer

    geom = _polygonal(geometry)
    if geom is None or geom.is_empty:
        return None, {"method": "none", "reason": "no_polygon"}
    c = geom.centroid
    epsg = _utm_epsg(c.x, c.y)
    fwd = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True).transform
    back = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True).transform
    local = transform(fwd, geom)
    area_m2 = float(local.area)

    used, applied, reason = local, 0.0, "polygon"
    if inset_m > 0:
        inner = local.buffer(-inset_m)
        if not inner.is_empty and inner.area >= min_pixels * PIXEL_M2:
            used, applied, reason = inner, float(inset_m), "polygon_inset"
        else:
            reason = "polygon_too_small_for_inset"
    out = transform(back, used)
    info = {
        "method": reason,
        "inset_m": applied,
        "utm_epsg": epsg,
        "area_m2": round(area_m2, 1),
        "reduced_area_m2": round(float(used.area), 1),
        "approx_pixels": int(used.area // PIXEL_M2),
    }
    return json.loads(json.dumps(mapping(out))), info   # plain lists, as Earth Engine expects
