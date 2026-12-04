"""Per-parcel NDVI series of the test farms from a run's archived NDVI maps (no Earth Engine).

    python Testing_farms/ndvi_series.py fmrun_2026-12-01_5350fe

Writes Testing_farms/out/ndvi_<run>.json: {parcel_id: {crop, sowing, harvest, series: [[date, mean, n]]}}.
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sitepaths  # noqa: E402
import config  # noqa: E402,F401  (drops a machine-wide PROJ_LIB that breaks rasterio)

import numpy as np  # noqa: E402
import rasterio  # noqa: E402


def main(run_id: str) -> None:
    sitepaths.load_env()
    from classification_monitoring.monitoring_runner import raster_root
    from farm_monitoring.state_updater import clip_to_parcel
    from fi_platform.storage import storage_from_env

    store = storage_from_env()
    parcels = [p for p in store.parcels.for_tenant("default", status="active", limit=1000)
               if (p.external_ref or "").startswith("tf:")]
    root = raster_root() / "farm_monitoring" / run_id
    out = {}
    for p in parcels:
        series = {}
        for g in sorted(root.iterdir()):
            pj = g / "products.json"
            if not pj.is_file():
                continue
            items = json.loads(pj.read_text())
            items = items.get("products", items) if isinstance(items, dict) else items
            for it in items:
                if it.get("product") != "ndvi" or not it.get("cog"):
                    continue
                try:
                    data = clip_to_parcel(g / it["cog"], p.geometry)
                except Exception:  # noqa: BLE001 - parcel not on this group's grid
                    continue
                if not data:
                    continue
                with rasterio.open(io.BytesIO(data)) as src:
                    a = src.read(1, masked=True).astype(float)
                vals = a.compressed()
                vals = vals[np.isfinite(vals)]
                if vals.size:
                    series[it["date"]] = [round(float(vals.mean()), 3), int(vals.size), it.get("sensor")]
        out[p.parcel_id] = {"crop": p.declared_crop, "village": p.lgd.village, "state": p.lgd.state,
                            "sowing": str(p.declared_sowing), "harvest": str(p.declared_harvest),
                            "series": sorted([d, *v] for d, v in series.items())}
        print(p.lgd.village, p.declared_crop, len(series))
    dest = HERE / "out" / f"ndvi_{run_id}.json"
    dest.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(dest)


if __name__ == "__main__":
    main(sys.argv[1])
