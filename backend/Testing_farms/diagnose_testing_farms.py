"""Re-run the engine for some test-farm parcels and keep the full engine document.

Uses the imagery cache from the real run, writes nothing to the database (in-memory
store, local blob folder) and saves each engine document to
``Testing_farms/out/docs/<village>_<as_of>.json`` for inspection.

    python Testing_farms/diagnose_testing_farms.py --as-of 2026-12-01 --village Bussapur
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sitepaths  # noqa: E402


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", default=date.today().isoformat())
    ap.add_argument("--village", action="append", help="village name (repeatable); default all")
    ap.add_argument("--crop", action="append")
    args = ap.parse_args(argv)
    sitepaths.load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    import os

    os.environ["FI_CACHE_SYNC"] = "off"          # read the local cache; never upload from a diagnostic
    from fi_platform.blobs import LocalBlobStore
    from fi_platform.storage import memory_storage, storage_from_env
    from farm_monitoring.state_updater import update_parcels
    from monitoring_package import ensure_importable

    ensure_importable()
    from src.raster import engine

    live = storage_from_env()
    parcels = [p for p in live.parcels.for_tenant("default", status="active", limit=1000)
               if (p.external_ref or "").startswith("tf:")
               and (not args.village or p.lgd.village in args.village)
               and (not args.crop or p.declared_crop in args.crop)]
    store = memory_storage()
    for p in parcels:
        store.parcels.put(p)
    docs = HERE / "out" / "docs"
    docs.mkdir(parents=True, exist_ok=True)

    def run(req, progress):
        req = engine.VillageRequest(**vars(req))     # the updater hands an injected engine a namespace
        doc = engine.run(req, progress=progress)
        from classification_monitoring.monitoring_runner import _jsonable

        name = f"{(req.lineage or {}).get('village') or 'x'}_{req.season}_{req.as_of}.json".replace(" ", "_")
        (docs / name).write_text(json.dumps(_jsonable(doc), indent=1, default=str), encoding="utf-8")
        return doc

    tmp = Path(tempfile.mkdtemp(prefix="fm_diag_"))
    rep = update_parcels(store, parcels, as_of=date.fromisoformat(args.as_of), village_normal=False,
                         blobs=LocalBlobStore(tmp / "bucket"), out_root=tmp / "runs", engine_run=run)
    print(json.dumps(rep.to_dict(), indent=1, default=str))


if __name__ == "__main__":
    main()
