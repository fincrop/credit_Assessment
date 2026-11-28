"""Earth Engine-backed checks the registry plugs in (land cover, boundary suggestion).

Both are slow (a 3-year Sentinel-2 pull, a delineation run), so the API runs
them only when asked: ``POST /v1/parcels?verify=true``, ``/verify``, or a pin.
"""
from __future__ import annotations

import logging
import math
from datetime import date
from typing import Any, Dict, Optional

from shapely.geometry import Point, mapping, shape

logger = logging.getLogger(__name__)

_COLLECTOR = None


def _collector():
    global _COLLECTOR
    if _COLLECTOR is None:
        from data_acquisition.satellite_collector import SatelliteDataCollector

        _COLLECTOR = SatelliteDataCollector(verbose=False)
    return _COLLECTOR


def land_cover_check(geometry: Dict[str, Any], area_ha: Optional[float]) -> Dict[str, Any]:
    """The credit pipeline's land-cover gate, over the parcel's polygon footprint."""
    from crop_analysis.land_cover_gate import classify_land_cover

    sat = _collector().collect_historical_data(geometry=geometry, field_area_ha=area_ha)
    centroid = shape(geometry).centroid
    return classify_land_cover(
        sat.get("continuous_data"),
        n_cycles=None,
        field_area_ha=area_ha,
        location={"latitude": centroid.y, "longitude": centroid.x},
        geospatial_prep=sat.get("geospatial_prep"),
    )


def _square_around(lat: float, lon: float, half_m: float) -> Dict[str, Any]:
    dlat = half_m / 111_320.0
    dlon = half_m / (111_320.0 * max(0.2, math.cos(math.radians(lat))))
    return {"type": "Polygon", "coordinates": [[[lon - dlon, lat - dlat], [lon + dlon, lat - dlat],
                                                [lon + dlon, lat + dlat], [lon - dlon, lat + dlat],
                                                [lon - dlon, lat - dlat]]]}


def suggest_boundary(lat: float, lon: float, area_ha: Optional[float],
                     year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """The delineated field containing the pin (or the nearest within 20 m). A suggestion only."""
    from crop_analysis.field_delineation import delineate

    side_m = math.sqrt(max(area_ha or 0.5, 0.1) * 10_000.0)
    aoi = _square_around(lat, lon, max(150.0, 2.0 * side_m))
    res = delineate(aoi, year=year or (date.today().year - 1), method="auto")
    pin = Point(lon, lat)
    best, best_d = None, None
    for feat in res.fields:
        g = shape(feat["geometry"])
        d = 0.0 if g.contains(pin) else g.distance(pin) * 111_320.0
        if best_d is None or d < best_d:
            best, best_d = g, d
    if best is None or best_d > 20.0:
        logger.info("no delineated field at the pin (%.5f, %.5f) via %s", lat, lon, res.method)
        return None
    return mapping(best)
