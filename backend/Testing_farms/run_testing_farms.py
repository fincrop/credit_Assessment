"""Run the Parcel State Updater over the test-farm parcels (external_ref ``tf:*``) only.

    python Testing_farms/run_testing_farms.py --as-of 2026-12-01 [--quick] [--plan]

Each parcel is monitored from sowing to the end of its own crop cycle (declared harvest,
else the crop's longest season from the Knowledge Library), never past it. ``--plan``
prints the engine runs without calling Earth Engine. The report goes to
``Testing_farms/out/run_<as_of>.json``.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sitepaths  # noqa: E402

from farm_monitoring.state_updater import monitoring_window, update_parcels  # noqa: E402


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", default=date.today().isoformat())
    ap.add_argument("--tenant", default="default")
    ap.add_argument("--quick", action="store_true", help="skip the 2019-2025 village normal")
    ap.add_argument("--plan", action="store_true", help="show the runs; no Earth Engine")
    ap.add_argument("--only", action="append", help="external_ref or parcel_id (repeatable)")
    args = ap.parse_args(argv)

    sitepaths.load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from fi_platform.storage import resolve_backend, storage_from_env

    store = storage_from_env()
    parcels = [p for p in store.parcels.for_tenant(args.tenant, status="active", limit=1000)
               if (p.external_ref or "").startswith("tf:")]
    if args.only:
        parcels = [p for p in parcels if p.external_ref in args.only or p.parcel_id in args.only]
    as_of = date.fromisoformat(args.as_of)
    print(f"store={resolve_backend()} parcels={len(parcels)} as_of={as_of}")
    for p in sorted(parcels, key=lambda q: (q.lgd.state or "", q.lgd.village or "")):
        end, why = monitoring_window(p, as_of)
        print(f"  {p.parcel_id} {p.lgd.state:10} {p.lgd.village or '':16} {p.declared_crop:10} "
              f"sow {p.declared_sowing} harv {p.declared_harvest} -> monitor to {end or why}")
    if args.plan:
        return
    report = update_parcels(store, parcels, as_of=as_of, village_normal=not args.quick)
    out = HERE / "out" / f"run_{as_of.isoformat()}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report.to_dict(), indent=1, default=str), encoding="utf-8")
    print(json.dumps(report.to_dict(), indent=1, default=str))


if __name__ == "__main__":
    main()
