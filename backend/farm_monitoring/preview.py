"""Archived parcel GeoTIFF -> smooth coloured PNG and a hover-value grid for the farm dashboard.

The 10 m pixels are resampled bilinearly onto a fine Web Mercator grid (about 1-2 m)
and cut to the exact farm polygon at that resolution, so the map shows a smooth field
shape, not blocky pixels spilling over the boundary. Colours are the six-class ramps of
the index colour templates (``palettes``): stepped classes, the same all season.
Class products (stress class, stage) are not interpolated: they keep their classes,
cut to the same polygon.

Inside the farm, a pixel with no data (cloud) is drawn grey, never filled with a
neighbour's colour; outside the farm everything is transparent.
"""
from __future__ import annotations

import io
import json
from typing import Any, Optional

import numpy as np

from farm_monitoring import palettes

PREVIEW_VERSION = 2              # bump when the rendering changes: stored previews of older versions are redrawn
TARGET_PX = 320                  # longest side of the preview, in pixels
MAX_FACTOR = 24
VALUES_PX = 96                   # longest side of the hover-value grid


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
    from rasterio.warp import Resampling, reproject

    out = np.full((h, w), np.nan, np.float32)
    reproject(arr.astype(np.float32), out, src_transform=src_transform, src_crs=src_crs, src_nodata=np.nan,
              dst_transform=dst_transform, dst_crs="EPSG:3857", dst_nodata=np.nan,
              resampling=Resampling.bilinear if bilinear else Resampling.nearest)
    return out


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
    if palettes.is_class_product(product):
        arr = np.where(arr > 0, arr, np.nan)
    dst_t, w, h = _grid(crs, transform, width, height, bounds, px)
    nodata_src = (~np.isfinite(arr)).astype(np.float32)
    smooth = not palettes.is_class_product(product)
    values = _warp(_fill_nearest(arr) if smooth else arr, crs, transform, dst_t, w, h, bilinear=smooth)
    nodata = _warp(nodata_src, crs, transform, dst_t, w, h, bilinear=False) > 0.5
    inside = _farm_mask(geometry, dst_t, w, h)
    return values, inside, nodata, dst_t, w, h


def render_preview(data: bytes, product: str, legend: Any = None, geometry: Optional[dict] = None) -> tuple[bytes, list]:
    """(PNG bytes, [[south, west], [north, east]]) for one archived GeoTIFF, cut to ``geometry``."""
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
