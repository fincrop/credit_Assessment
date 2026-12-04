"""Farm Monitoring: per-timestamp GeoTIFF archive, console listing, storage status, Supabase schema file."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from fastapi import Response

from fi_platform.blobs import LocalBlobStore
from fi_platform.storage import Parcel, memory_storage
from fi_platform.storage.postgres import SCHEMA_SQL

from farm_monitoring import api as fm_api
from farm_monitoring.archive import archive_engine_products, archive_raster, raster_key, raster_listing

SQUARE = {"type": "Polygon", "coordinates": [[[70.80, 22.30], [70.801, 22.30], [70.801, 22.301],
                                              [70.80, 22.301], [70.80, 22.30]]]}


@pytest.fixture
def setup(tmp_path):
    store = memory_storage()
    parcel = store.parcels.put(Parcel(geometry=SQUARE, tenant="t1", external_ref="f1:p1", declared_crop="Cotton"))
    return store, LocalBlobStore(tmp_path / "blobs"), parcel


def test_archive_one_timestamp(setup):
    store, blobs, parcel = setup
    rec = archive_raster(store, blobs, parcel, "ndvi", b"II*\x00tif", observed_on=date(2026, 8, 14),
                         season="kharif", year=2026, sensor="S2", stage="flowering")
    assert rec.blob_key == f"t1/{parcel.parcel_id}/2026/kharif/2026-08-14/ndvi.tif"
    assert blobs.get(rec.blob_key) == b"II*\x00tif" and rec.size_bytes == 7 and len(rec.sha256) == 64
    assert rec.crop == "Cotton" and rec.stage == "flowering" and rec.blob_store == "local"
    again = archive_raster(store, blobs, parcel, "ndvi", b"new", observed_on=date(2026, 8, 14),
                           season="kharif", year=2026)
    assert again.raster_id == rec.raster_id and len(store.rasters.for_parcel(parcel.parcel_id)) == 1


def test_unknown_product_is_kept_as_other(setup):
    store, blobs, parcel = setup
    rec = archive_raster(store, blobs, parcel, "lst_day", b"x", observed_on=date(2026, 8, 1))
    assert rec.product == "other" and rec.meta["product_name"] == "lst_day"
    assert raster_key("t", "p", "ndvi", None, None, None) == "t/p/na/na/season/ndvi.tif"


def test_archive_engine_products(setup, tmp_path):
    store, blobs, parcel = setup
    run = tmp_path / "run"
    (run / "cog").mkdir(parents=True)
    (run / "cog" / "ndvi_2026-08-14.tif").write_bytes(b"a")
    (run / "cog" / "stress_class_2026-08-14.tif").write_bytes(b"b")
    (run / "products.json").write_text(json.dumps({"products": [
        {"product": "ndvi", "date": "2026-08-14", "sensor": "S2", "clear_fraction": 0.9,
         "cog": "cog/ndvi_2026-08-14.tif", "bounds": [[22.3, 70.8], [22.301, 70.801]]},
        {"product": "stress_class", "date": "2026-08-14", "cog": "cog/stress_class_2026-08-14.tif"},
        {"product": "vh", "date": "2026-08-10", "cog": "cog/vh_2026-08-10.tif"},          # missing: skipped
    ]}), encoding="utf-8")
    recs = archive_engine_products(store, blobs, parcel, run, season="kharif", year=2026, source_run="job_1")
    assert sorted(r.product for r in recs) == ["ndvi", "stress_class"]
    assert recs[0].clear_fraction == 0.9 and recs[0].source_run == "job_1"
    with pytest.raises(FileNotFoundError):
        archive_engine_products(store, blobs, parcel, tmp_path / "nope", season="kharif", year=2026)


def test_listing_and_download_endpoints(setup):
    store, blobs, parcel = setup
    rec = archive_raster(store, blobs, parcel, "ndvi", b"tif", observed_on=date(2026, 8, 14))
    assert raster_listing(store, blobs, parcel.parcel_id)[0]["download_url"] is None        # local: via the API

    listed = fm_api.list_parcels(status=None, village=None, limit=50, x_tenant="t1", store=store)
    assert listed["count"] == 1 and listed["parcels"][0]["parcel_id"] == parcel.parcel_id
    assert fm_api.list_parcels(status=None, village=None, limit=50, x_tenant="other", store=store)["count"] == 0

    out = fm_api.list_parcel_rasters(parcel.parcel_id, product=None, x_tenant="t1", store=store, blobs=blobs)
    assert out["count"] == 1 and out["rasters"][0]["raster_id"] == rec.raster_id
    resp = fm_api.download_parcel_raster(parcel.parcel_id, rec.raster_id, x_tenant="t1", store=store, blobs=blobs)
    assert isinstance(resp, Response) and resp.body == b"tif"
    with pytest.raises(Exception) as err:                       # another tenant cannot read it
        fm_api.list_parcel_rasters(parcel.parcel_id, product=None, x_tenant="other", store=store, blobs=blobs)
    assert getattr(err.value, "status_code", None) == 404


def test_storage_status_never_leaks_secrets(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:s3cret@db.example:6543/postgres")
    monkeypatch.setenv("SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "service-role-secret")
    monkeypatch.setenv("STORAGE_BUCKET", "farm-monitoring")
    monkeypatch.delenv("FI_STORAGE", raising=False)
    out = fm_api.storage_status()
    assert out == {"records": "supabase", "rasters": "supabase", "bucket": "farm-monitoring",
                   "supabase_database": True, "supabase_storage": True}
    assert "s3cret" not in json.dumps(out) and "service-role-secret" not in json.dumps(out)


def test_migration_file_matches_the_schema():
    """The migration files, in order, are exactly the schema the API creates on first use."""
    folder = Path(__file__).resolve().parents[1] / "supabase" / "migrations"
    bodies = []
    for f in sorted(folder.glob("*.sql")):
        sql = f.read_text(encoding="utf-8")
        bodies.append("\n".join(line for line in sql.splitlines() if not line.startswith("--")).strip())
    assert "\n\n".join(bodies) == SCHEMA_SQL.strip()
