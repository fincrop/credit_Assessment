"""Archived parcel GeoTIFF -> coloured PNG and a hover-value grid for the farm dashboard.

The 10 m pixels are resampled bilinearly onto a grid SUBDIV times finer (5 m cells), and
those cells are drawn as small squares on a fine Web Mercator grid (about 1-2 m) cut to
the exact farm polygon. The map keeps a light pixel texture, so it reads as satellite
pixels rather than a painted surface, without the hard 10 m blocks. Colours are the
six-class ramps of the index colour templates (``palettes``), the same all season.

Class products (stress class, stage) are never averaged into in-between classes: each
class is resampled as its own share and the largest share wins, so class patches get the
same soft-pixel shapes as the indices. Edge pixels the engine leaves out (the inset that
keeps neighbouring fields out of the score) take the class of the field next to them,
for display only.

Inside the farm, a pixel with no data (cloud) is drawn grey, never filled with a
neighbour's colour; outside the farm everything is transparent.
"""
from __future__ import annotations

import io
import json
import threading
from typing import Any, Optional

import numpy as np

from farm_monitoring import palettes

PREVIEW_VERSION = 3              # bump when the rendering changes: stored previews of older versions are redrawn
TARGET_PX = 320                  # longest side of the preview, in pixels
MAX_FACTOR = 24
VALUES_PX = 96                   # longest side of the hover-value grid
SUBDIV = 2                       # interpolated cells per 10 m pixel side: 5 m texture, not a painted surface
CLASS_SOFTEN_PX = 0.8            # class products: blur (in 10 m pixels) before the largest-share vote
EDGE_PX = 3.0                    # class products: missing pixels this close to the farm edge are the engine's inset


# GDAL / rasterio reads here are not reliable from several threads at once (a dataset can open
# without its geotransform), so every raster read, warp and write in Farm Monitoring holds this lock.
# Network work (uploads, database) runs outside it.
RASTER_LOCK = threading.RLock()


def _hex(h: str) -> tuple[int, int, int]:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def _fill_nearest(arr: np.ndarray) -> np.ndarray:
    """NaN pixels take their nearest valid neighbour (only so bilinear edges are not darkened;
    the no-data mask is kept separately and drawn grey)."""
    from scipy.ndimage import distance_transform_edt

    bad = ~np.isfinite(arr)
    if not bad.any() or bad.all():
        return arr
    idx = distance_transform_edt(bad, return_distances=False, return_indices=True)
    return arr[tuple(idx)]


def _colorize(values: np.ndarray, product: str) -> np.ndarray:
    rgba = np.zeros((*values.shape, 4), np.uint8)
    if palettes.is_class_product(product):
        for v, color, *_ in palettes.CLASS_PRODUCTS[product]["classes"]:
            m = np.isfinite(values) & (np.rint(values) == v)
            rgba[m, :3] = _hex(color)
            rgba[m, 3] = 255
        return rgba
    classes = palettes.RAMPS[product]["classes"]
    finite = np.isfinite(values)
    out_idx = np.zeros(values.shape, int)
    for i, (lo, *_rest) in enumerate(classes):
        if lo is not None:
            out_idx[finite & (values >= lo)] = i
    for i, (_lo, color, *_rest) in enumerate(classes):
        m = finite & (out_idx == i)
        rgba[m, :3] = _hex(color)
        rgba[m, 3] = 255
    return rgba


def _grid(src_crs, src_transform, width, height, bounds, px: int):
    """A Web Mercator grid on the raster's exact footprint, longest side about ``px`` pixels.

    The footprint is not snapped to whole pixels, so the PNG, the hover grid and the
    raster record's lat/lon bounds all describe the same rectangle.
    """
    from rasterio.transform import from_bounds
    from rasterio.warp import transform_bounds

    left, bottom, right, top = transform_bounds(src_crs, "EPSG:3857", *bounds)
    span = max(right - left, top - bottom)
    w = max(1, int(round(px * (right - left) / span)))
    h = max(1, int(round(px * (top - bottom) / span)))
    return from_bounds(left, bottom, right, top, w, h), w, h


def _warp(arr: np.ndarray, src_crs, src_transform, dst_transform, w: int, h: int, bilinear: bool) -> np.ndarray:
    """Onto the display grid. ``bilinear``: interpolated on a SUBDIV-times finer grid in the
    raster's own projection first, then drawn as squares (nearest) at display resolution."""
    from rasterio.warp import Resampling, reproject

    src = arr.astype(np.float32)
    t = src_transform
    if bilinear and SUBDIV > 1:
        fine = np.full((src.shape[0] * SUBDIV, src.shape[1] * SUBDIV), np.nan, np.float32)
        t = src_transform * src_transform.scale(1 / SUBDIV, 1 / SUBDIV)
        reproject(src, fine, src_transform=src_transform, src_crs=src_crs, src_nodata=np.nan,
                  dst_transform=t, dst_crs=src_crs, dst_nodata=np.nan, resampling=Resampling.bilinear)
        src = fine
    out = np.full((h, w), np.nan, np.float32)
    reproject(src, out, src_transform=t, src_crs=src_crs, src_nodata=np.nan,
              dst_transform=dst_transform, dst_crs="EPSG:3857", dst_nodata=np.nan,
              resampling=Resampling.bilinear if bilinear and SUBDIV <= 1 else Resampling.nearest)
    return out


def _src_inside(geometry: Optional[dict], src_crs, src_transform, shape) -> Optional[np.ndarray]:
    """Pixels of the source raster whose centre is inside the farm."""
    from rasterio.features import geometry_mask
    from rasterio.warp import transform_geom

    if not geometry or geometry.get("type") == "Point":
        return None
    geom = transform_geom("EPSG:4326", src_crs.to_string(), geometry)
    return geometry_mask([geom], out_shape=shape, transform=src_transform, invert=True, all_touched=True)


def _class_layers(arr: np.ndarray, product: str, geometry, crs, transform, dst_t, w: int, h: int):
    """(class values, no-data mask) on the display grid.

    Pixels the engine marked as its unscored edge ring (EDGE_NOT_SCORED, -1) take the nearest
    class; NaN (cloud) stays missing. Maps stored before that marker existed: missing pixels
    within EDGE_PX of the farm edge are taken as the ring.
    """
    from scipy.ndimage import distance_transform_edt, gaussian_filter

    edge = np.isfinite(arr) & (arr <= 0)
    arr = np.where(arr > 0, arr, np.nan)
    missing = ~np.isfinite(arr)
    if edge.any():
        keep_missing = missing & ~edge
    elif missing.any() and not missing.all():
        inside = _src_inside(geometry, crs, transform, arr.shape)
        # Padded with "outside": the clip ends at the farm, so the raster border is a farm edge too.
        depth = (distance_transform_edt(np.pad(inside, 1))[1:-1, 1:-1] if inside is not None
                 else np.full(arr.shape, np.inf))
        keep_missing = missing & (depth > EDGE_PX)
    else:
        keep_missing = missing
    filled = np.where(keep_missing, np.nan, _fill_nearest(arr))
    codes = [int(v) for v, *_ in palettes.CLASS_PRODUCTS[product]["classes"]]
    best = np.full((h, w), -1.0, np.float32)
    values = np.full((h, w), np.nan, np.float32)
    known = np.isfinite(filled)
    for c in codes:
        share = (np.rint(np.where(known, filled, -99)) == c).astype(np.float32)
        if not share.any():
            continue
        # A light blur before the largest-share vote rounds the 10 m block corners into field patches.
        share = gaussian_filter(share, CLASS_SOFTEN_PX, mode="nearest")
        sm = _warp(share, crs, transform, dst_t, w, h, bilinear=True)
        win = np.isfinite(sm) & (sm > best)
        best[win] = sm[win]
        values[win] = c
    nodata = _warp(keep_missing.astype(np.float32), crs, transform, dst_t, w, h, bilinear=False) > 0.5
    return values, nodata


def _farm_mask(geometry: Optional[dict], transform, w: int, h: int) -> np.ndarray:
    from rasterio.features import geometry_mask
    from rasterio.warp import transform_geom

    if not geometry or geometry.get("type") == "Point":
        return np.ones((h, w), bool)
    geom = transform_geom("EPSG:4326", "EPSG:3857", geometry)
    return geometry_mask([geom], out_shape=(h, w), transform=transform, invert=True, all_touched=False)


def _bounds_4326(transform, w: int, h: int) -> list:
    from rasterio.warp import transform_bounds

    left, top = transform.c, transform.f
    right, bottom = left + transform.a * w, top + transform.e * h
    west, south, east, north = transform_bounds("EPSG:3857", "EPSG:4326", left, bottom, right, top)
    return [[south, west], [north, east]]


def _layers(data: bytes, product: str, geometry: Optional[dict], px: int):
    """(values, inside-farm mask, no-data mask, transform, w, h) on a Web Mercator grid."""
    from rasterio.io import MemoryFile

    with MemoryFile(data) as mem, mem.open() as src:
        arr = src.read(1, masked=True).astype("float32").filled(np.nan)
        crs, transform, width, height, bounds = src.crs, src.transform, src.width, src.height, src.bounds
    dst_t, w, h = _grid(crs, transform, width, height, bounds, px)
    if palettes.is_class_product(product):
        values, nodata = _class_layers(arr, product, geometry, crs, transform, dst_t, w, h)
    else:
        nodata_src = (~np.isfinite(arr)).astype(np.float32)
        values = _warp(_fill_nearest(arr), crs, transform, dst_t, w, h, bilinear=True)
        nodata = _warp(nodata_src, crs, transform, dst_t, w, h, bilinear=False) > 0.5
    inside = _farm_mask(geometry, dst_t, w, h)
    return values, inside, nodata, dst_t, w, h


def render_preview(data: bytes, product: str, legend: Any = None, geometry: Optional[dict] = None) -> tuple[bytes, list]:
    """(PNG bytes, [[south, west], [north, east]]) for one archived GeoTIFF, cut to ``geometry``."""
    with RASTER_LOCK:
        return _render_preview(data, product, geometry)


def _render_preview(data: bytes, product: str, geometry: Optional[dict]) -> tuple[bytes, list]:
    from PIL import Image

    if not palettes.is_class_product(product) and product not in palettes.RAMPS:
        raise ValueError(f"no colour template for product {product!r}")
    values, inside, nodata, dst_t, w, h = _layers(data, product, geometry, TARGET_PX)
    rgba = _colorize(values, product)
    grey = inside & (nodata | ~np.isfinite(values))
    rgba[grey, :3] = _hex(palettes.NO_DATA)
    rgba[grey, 3] = 255
    rgba[~inside, 3] = 0
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, format="PNG", optimize=True)
    return buf.getvalue(), _bounds_4326(dst_t, w, h)


def value_grid(data: bytes, product: str, geometry: Optional[dict] = None) -> dict:
    """Values on a coarse Web Mercator grid for map hover: null outside the farm or under cloud."""
    with RASTER_LOCK:
        values, inside, nodata, dst_t, w, h = _layers(data, product, geometry, VALUES_PX)
    ok = inside & ~nodata & np.isfinite(values)
    nd = 0 if palettes.is_class_product(product) else 3
    flat = [round(float(v), nd) if k else None for v, k in zip(values.ravel(), ok.ravel())]
    left, top = dst_t.c, dst_t.f
    return {"product": product, "width": w, "height": h,
            "bounds_3857": [left, top + dst_t.e * h, left + dst_t.a * w, top],
            "bounds": _bounds_4326(dst_t, w, h), "values": flat}


def value_grid_json(data: bytes, product: str, geometry: Optional[dict] = None) -> bytes:
    return json.dumps(value_grid(data, product, geometry), separators=(",", ":")).encode("utf-8")
