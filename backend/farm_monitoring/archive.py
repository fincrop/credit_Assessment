"""Per-parcel GeoTIFF archive (Farm Monitoring).

Every monitored timestamp of a parcel keeps its GeoTIFFs: the pixels go to the
blob store (the Supabase Storage bucket in production, a local folder otherwise)
and a ``ParcelRaster`` record (Supabase Postgres) indexes them with the date,
product, sensor and the crop information known at that time.

    key = <tenant>/<parcel_id>/<year>/<season>/<YYYY-MM-DD | season>/<product>.tif

Archiving the same parcel, product and date again replaces both the file and the record.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date
from pathlib import Path
from typing import Any, Optional, get_args

from fi_platform.blobs import BlobStore, blob_store_from_env
from fi_platform.storage import Parcel, ParcelRaster, Storage
from fi_platform.storage.models import RasterProduct

logger = logging.getLogger(__name__)

ARCHIVE_DIR = Path(__file__).resolve().parent / "archive"      # local fallback (git-ignored)
_PRODUCTS = set(get_args(RasterProduct))


def default_blob_store() -> BlobStore:
    """Supabase bucket when SUPABASE_URL / SUPABASE_KEY / STORAGE_BUCKET are set, else ``farm_monitoring/archive``."""
    return blob_store_from_env(default_dir=ARCHIVE_DIR)


def raster_key(tenant: str, parcel_id: str, product: str, observed_on: Optional[date],
               season: Optional[str], year: Optional[int]) -> str:
    when = observed_on.isoformat() if observed_on else "season"
    return "/".join([tenant or "default", parcel_id, str(year or "na"), season or "na", when, f"{product}.tif"])


def preview_key(blob_key: str, version: int = 0, kind: str = "preview.png") -> str:
    """Where the PNG preview (or hover-value grid) of an archived GeoTIFF lives in the blob store."""
    stem = blob_key[:-4] if blob_key.endswith(".tif") else blob_key
    return f"{stem}.{kind}" if not version else f"{stem}.v{version}.{kind}"


def render_and_store_preview(blobs: BlobStore, parcel: Parcel, product: str, blob_key: str, data: bytes) -> dict:
    """Render the dashboard PNG and hover-value grid of one GeoTIFF, store both, and return the
    raster meta keys that point at them (``preview_version`` says which rendering they are)."""
    from farm_monitoring.preview import PREVIEW_VERSION, render_preview, value_grid_json

    png, bounds = render_preview(data, product, geometry=parcel.geometry)
    pkey = preview_key(blob_key, PREVIEW_VERSION, "preview.png")
    vkey = preview_key(blob_key, PREVIEW_VERSION, "values.json")
    blobs.put(pkey, png, "image/png")
    blobs.put(vkey, value_grid_json(data, product, parcel.geometry), "application/json")
    return {"preview_key": pkey, "values_key": vkey, "preview_bounds": bounds, "preview_version": PREVIEW_VERSION}


def archive_raster(store: Storage, blobs: BlobStore, parcel: Parcel, product: str, data: bytes, *,
                   observed_on: Optional[date] = None, season: Optional[str] = None, year: Optional[int] = None,
                   sensor: Optional[str] = None, clear_fraction: Optional[float] = None,
                   bounds: Optional[list] = None, crop: Optional[str] = None, stage: Optional[str] = None,
                   source_run: Optional[str] = None, meta: Optional[dict] = None) -> ParcelRaster:
    """Upload one GeoTIFF and index it."""
    kind = product if product in _PRODUCTS else "other"
    extra = dict(meta or {})
    if kind == "other":
        extra.setdefault("product_name", product)
    key = raster_key(parcel.tenant, parcel.parcel_id, product, observed_on, season, year)
    blobs.put(key, data, "image/tiff")
    from farm_monitoring import palettes

    if palettes.legend(product) is not None:
        # The dashboard shows a coloured PNG of every raster: render it once, here, not per view.
        try:
            extra.update(render_and_store_preview(blobs, parcel, product, key, data))
        except Exception as exc:  # noqa: BLE001 - a preview is a convenience; the GeoTIFF is the record
            logger.warning("preview render failed for %s: %s", key, exc)
    record = ParcelRaster(
        parcel_id=parcel.parcel_id, tenant=parcel.tenant, product=kind, observed_on=observed_on,
        season=season, year=year, sensor=sensor, clear_fraction=clear_fraction, blob_key=key,
        blob_store=blobs.backend, size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
        bounds=bounds, crop=crop or parcel.declared_crop, stage=stage, source_run=source_run, meta=extra,
    )
    return store.rasters.put(record)


def archive_engine_products(store: Storage, blobs: BlobStore, parcel: Parcel, raster_dir: str | Path, *,
                            season: Optional[str], year: Optional[int], source_run: Optional[str] = None,
                            crop: Optional[str] = None, stage: Optional[str] = None) -> list[ParcelRaster]:
    """Archive every COG a raster-engine run listed in its ``products.json``.

    The engine writes one COG per product and date (``cog/<product>_<date>.tif``);
    a missing file is skipped and logged, never fatal.
    """
    root = Path(raster_dir)
    manifest = root / "products.json"
    if not manifest.is_file():
        raise FileNotFoundError(f"no products.json in {root}")
    items = (json.loads(manifest.read_text(encoding="utf-8")) or {}).get("products") or []
    out: list[ParcelRaster] = []
    for item in items:
        cog = item.get("cog")
        path = (root / cog) if cog else None
        if path is None or not path.is_file():
            logger.warning("raster product %s missing on disk: %s", item.get("product"), cog)
            continue
        day = date.fromisoformat(item["date"]) if item.get("date") else None
        out.append(archive_raster(
            store, blobs, parcel, str(item.get("product") or "other"), path.read_bytes(),
            observed_on=day, season=season, year=year, sensor=item.get("sensor"),
            clear_fraction=item.get("clear_fraction"), bounds=item.get("bounds"), crop=crop, stage=stage,
            source_run=source_run, meta={"note": item.get("note") or "", "legend": item.get("legend")},
        ))
    return out


def raster_listing(store: Storage, blobs: BlobStore, parcel_id: str, product: Optional[str] = None,
                   expires_in: int = 3600) -> list[dict[str, Any]]:
    """The parcel's archived rasters, each with a time-limited download URL when the store has one."""
    from concurrent.futures import ThreadPoolExecutor

    records = store.rasters.for_parcel(parcel_id, product)

    def sign(r):
        if r.blob_store != blobs.backend:
            return None
        try:
            return blobs.url(r.blob_key, expires_in=expires_in)
        except Exception as exc:  # noqa: BLE001 - a signing failure must not hide the index
            logger.warning("could not sign %s: %s", r.blob_key, exc)
            return None

    # One signing request per raster: in parallel, or a season of rasters takes minutes.
    with ThreadPoolExecutor(max_workers=16) as pool:
        urls = list(pool.map(sign, records))
    rows = []
    for r, url in zip(records, urls):
        doc = r.model_dump(mode="json")
        doc["download_url"] = url
        rows.append(doc)
    return rows
