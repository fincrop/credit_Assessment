"""Promote ``plot_key`` to ``parcel_id``: register every ``farm_info.farms[]`` plot (WP5).

Each plot becomes a parcel with ``external_ref = "<farmer_id>:<plot_key>"`` and
source ``agristack``, so re-running the backfill is a no-op (idempotent on
external_ref) and the credit side's plot_key maps one-to-one to a parcel.
Plot keys come from ``assign_plot_keys``, the same function the credit pipeline
uses, so both sides agree on the key.

Run from backend/ (writes to Supabase when DATABASE_URL is set, else MongoDB):

    python -m farm_monitoring.registry.backfill --dry-run          # counts only
    python -m farm_monitoring.registry.backfill --limit 50
"""
from __future__ import annotations

import argparse
import logging
from collections import Counter
from typing import Any, Dict, Iterable, Optional

import sitepaths  # noqa: F401  (backend/common on sys.path when run with -m from backend/)
from fi_platform.storage import Conflict, Storage

from credit_assessment.assessment.multi_farm_assessor import assign_plot_keys
from farm_monitoring.registry.service import RegistrationError, RegistrationRequest, register_parcel

logger = logging.getLogger(__name__)

LGD_FIELDS = {"state": "state", "district": "district", "taluka": "taluka", "village": "village",
              "state_lgd_code": "state_code", "district_lgd_code": "district_code",
              "taluka_lgd_code": "taluka_code", "village_lgd_code": "village_code"}


def external_ref(farmer_id: str, plot_key: str) -> str:
    return f"{farmer_id}:{plot_key}"


def _geometry(farm: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    g = farm.get("geometry")
    return g if isinstance(g, dict) and g.get("type") else None


def _pin(farm: Dict[str, Any]) -> Optional[Dict[str, float]]:
    c = farm.get("centroid") or {}
    lat = c.get("lat", c.get("latitude")) if isinstance(c, dict) else None
    lon = c.get("lon", c.get("lng", c.get("longitude"))) if isinstance(c, dict) else None
    if lat is None and farm.get("lat") is not None:
        lat, lon = farm.get("lat"), farm.get("lon", farm.get("lng"))
    try:
        return {"lat": float(lat), "lon": float(lon)} if lat is not None and lon is not None else None
    except (TypeError, ValueError):
        return None


def _lgd(doc: Dict[str, Any], farm: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for src, dst in LGD_FIELDS.items():
        v = farm.get(src, doc.get(src))
        if v not in (None, ""):
            out[dst] = str(v)
    return out


def backfill(farm_docs: Iterable[Dict[str, Any]], store: Storage, *, tenant: str = "default",
             dry_run: bool = False) -> Dict[str, Any]:
    counts: Counter = Counter()
    for doc in farm_docs:
        farmer_id = str(doc.get("farmer_id") or doc.get("_id") or "").strip()
        if not farmer_id:
            counts["skipped_no_farmer_id"] += 1
            continue
        for farm in assign_plot_keys(list(doc.get("farms") or [])):
            geometry, pin = _geometry(farm), _pin(farm)
            area = farm.get("area_ha", farm.get("field_area_ha"))
            if geometry is None and (pin is None or not area):
                counts["skipped_no_location"] += 1
                continue
            req = RegistrationRequest(
                tenant=tenant, external_ref=external_ref(farmer_id, farm["plot_key"]),
                geometry=geometry, pin=None if geometry else pin,
                area_ha=float(area) if area else None,
                declared_crop=farm.get("primary_crop") or farm.get("crop_hint"),
                lgd=_lgd(doc, farm), source="agristack",
            )
            if dry_run:
                counts["would_register"] += 1
                continue
            try:
                res = register_parcel(req, store)
            except (RegistrationError, Conflict, ValueError) as exc:
                counts["errors"] += 1
                logger.warning("plot %s not registered: %s", req.external_ref, exc)
                continue
            counts["registered" if res.created else "already_registered"] += 1
            counts[f"status_{res.parcel.status}"] += 1
    return dict(counts)


def main(argv: Optional[list] = None) -> None:          # pragma: no cover - needs Mongo
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--tenant", default="default")
    args = ap.parse_args(argv)

    from fi_platform.storage import storage_from_env

    sitepaths.load_env()

    from mongodb_helper import MongoDBHelper      # existing credit-side reader of farm_info

    helper = MongoDBHelper()
    cursor = helper.db["farm_info"].find({}, {"farmer_id": 1, "farms": 1, "state": 1, "district": 1,
                                              "taluka": 1, "village": 1})
    if args.limit:
        cursor = cursor.limit(args.limit)
    print(backfill(cursor, storage_from_env(), tenant=args.tenant, dry_run=args.dry_run))


if __name__ == "__main__":                              # pragma: no cover
    main()
