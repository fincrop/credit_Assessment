"""Register the farms in ``farms_by_region_crop.json`` as test parcels.

Run from ``backend/``:

    python Testing_farms/load_testing_farms.py                 # dry run, pilot set, nothing written
    python Testing_farms/load_testing_farms.py --all           # dry run, every usable farm
    python Testing_farms/load_testing_farms.py --commit        # register the pilot set (FI_STORAGE / DATABASE_URL)

Registration is offline (viability, pixel class, LGD); no Earth Engine call is made.
Parcels go to the console tenant (``default``), registered by the admin login so they
show on /farm-monitoring, with ``external_ref = "tf:<record _id>"`` and no farmer
name or mobile number.

What the loader fixes or flags (see the manifest it writes):
  * ``area`` is stored in acres for most records (about 2.47 x the polygon) and in
    hectares for a few: the unit is detected from the polygon, otherwise left out;
  * the same polygon stored several times (sometimes with different crops) becomes
    one parcel; the conflicting labels are listed;
  * records outside India, crops sown after the as-of date, and states that do not
    match the coordinates are excluded or flagged;
  * ``cropEdit == "Model"`` labels are kept as the declared crop (the engine checks
    them) but marked ``label_source = model``: they are not ground truth.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sitepaths  # noqa: E402,F401  (puts backend/ and backend/common on sys.path)

from farm_monitoring.registry.service import RegistrationRequest, register_parcel  # noqa: E402
from fi_platform.storage import memory_storage, storage_from_env  # noqa: E402

TENANT = "default"                      # the tenant the console sends (FI_TENANT)
REGISTERED_BY = "admin@agristack.gov.in"   # console admin (role admin, no organisation)
DEFAULT_SOURCE = HERE / "farms_by_region_crop.json"
ACRES_PER_HA = 2.4710538

# Pilot: kharif crops with farmer-entered labels and sensible dates.
PILOT = {
    ("Gujarat", "Groundnut"): None,         # all 4 (Rajula, Amreli)
    ("Telangana", "Cotton"): None,
    ("Punjab", "Rice"): None,
    ("Telangana", "Maize"): None,           # the one sown on the as-of date is skipped by the date rule
    ("Gujarat", "Potato"): None,
    ("Maharashtra", "Potato"): None,
}

# Removed from the test set on the owner's request (6 Dec 2026): the Pune potato farm, where no crop
# was ever seen in the imagery.
REMOVED = {"tf:6acf2df85302dd4cce99033a"}

# Test-fixture only: district for (state, city) where it is certain. Everything else
# runs on state-level knowledge, which is what the resolver would do anyway.
DISTRICTS = {
    ("Gujarat", "Rajula"): "Amreli",
    ("Gujarat", "Vijapur Taluka"): "Mehsana",
    ("Maharashtra", "Pune"): "Pune",
    ("Punjab", "Fatehgarh Sahib"): "Fatehgarh Sahib",
}

# Rough state boxes (lat_min, lat_max, lon_min, lon_max) to catch a state that does
# not match the coordinates. A flag only; nothing is corrected automatically.
STATE_BOX = {
    "Gujarat": (20.1, 24.7, 68.1, 74.5), "Maharashtra": (15.6, 22.1, 72.6, 80.9),
    "Telangana": (15.8, 19.95, 77.2, 81.4), "Punjab": (29.5, 32.6, 73.8, 77.0),
    "Haryana": (27.6, 31.0, 74.4, 77.6), "Uttar Pradesh": (23.8, 30.5, 77.0, 84.7),
    "Tamil Nadu": (8.0, 13.6, 76.2, 80.4), "Rajasthan": (23.0, 30.2, 69.4, 78.3),
    "Bihar": (24.2, 27.6, 83.3, 88.3), "Delhi": (28.4, 28.9, 76.8, 77.4),
}

SOWING_TYPES = {"ds": "direct_sowing", "direct sowing": "direct_sowing",
                "tp": "transplanting", "transplanting": "transplanting", "ratoon": "ratoon"}


def _day(text):
    try:
        return date.fromisoformat(str(text)[:10]) if text else None
    except ValueError:
        return None


def polygon(points: list[dict]) -> dict | None:
    ring = [[float(p["longitude"]), float(p["latitude"])] for p in points or []]
    if len(ring) < 3:
        return None
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    return {"type": "Polygon", "coordinates": [ring]}


def polygon_ha(geom: dict) -> float:
    ring = geom["coordinates"][0]
    lat0 = sum(y for _, y in ring) / len(ring)
    r = 6371008.8
    xy = [(math.radians(x) * r * math.cos(math.radians(lat0)), math.radians(y) * r) for x, y in ring]
    a = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(xy, xy[1:]))
    return abs(a) / 2 / 1e4


def area_ha(stored, geom_ha: float) -> tuple[float | None, str]:
    try:
        value = float(stored)
    except (TypeError, ValueError):
        return None, "missing"
    if geom_ha <= 0 or value <= 0:
        return None, "missing"
    ratio = value / geom_ha
    if 2.2 <= ratio <= 2.75:
        return value / ACRES_PER_HA, "acres"
    if 0.85 <= ratio <= 1.15:
        return value, "hectares"
    return None, f"unknown (stored/polygon = {ratio:.2f})"


def centroid(geom: dict) -> tuple[float, float]:
    ring = geom["coordinates"][0][:-1]
    return sum(y for _, y in ring) / len(ring), sum(x for x, _ in ring) / len(ring)


def plan(source: Path, as_of: date, pilot_only: bool) -> dict:
    data = json.loads(source.read_text(encoding="utf-8"))
    by_geom: dict[str, dict] = {}
    excluded, flags = [], []
    for g in data["groups"]:
        for f in g["farms"]:
            ref = f"tf:{f['_id']}"
            country, state, crop = g["country"], g["state"], g["crop"]
            item = {"external_ref": ref, "country": country, "state": state, "city": f.get("city"),
                    "crop": crop, "sowing": f.get("sowing_date"),
                    "label_source": "model" if f.get("cropEdit") == "Model" else
                                    "farmer" if f.get("cropEdit") == "User" else "unknown"}
            geom = polygon(f.get("co-ordinates"))
            if geom is None:
                excluded.append({**item, "reason": "no polygon"})
                continue
            lat, lon = centroid(geom)
            item["centroid"] = [round(lat, 5), round(lon, 5)]
            if country != "India":
                excluded.append({**item, "reason": "outside India: no knowledge for this country"})
                continue
            box = STATE_BOX.get(state)
            if box and not (box[0] <= lat <= box[1] and box[2] <= lon <= box[3]):
                excluded.append({**item, "reason": f"coordinates are not in {state}"})
                continue
            if pilot_only and (state, crop) not in PILOT:
                continue
            if ref in REMOVED:
                excluded.append({**item, "reason": "removed from the test set by the owner"})
                continue
            sow = _day(f.get("sowing_date"))
            if sow is None or sow >= as_of:
                excluded.append({**item, "reason": f"sown on/after the as-of date {as_of} (sowing {sow})"})
                continue
            key = json.dumps(geom, sort_keys=True)
            if key in by_geom:
                first = by_geom[key]
                first.setdefault("duplicates", []).append({k: item[k] for k in
                                                           ("external_ref", "crop", "sowing", "label_source")})
                if crop != first["crop"]:
                    flags.append({"external_ref": first["external_ref"],
                                  "flag": f"same polygon also stored as {crop} ({item['external_ref']})"})
                continue
            geom_ha = polygon_ha(geom)
            ha, unit = area_ha(f.get("area"), geom_ha)
            harvest = _day(f.get("harvest_date"))
            if harvest and harvest <= sow:
                flags.append({"external_ref": ref, "flag": f"harvest {harvest} not after sowing {sow}; ignored"})
                harvest = None
            if unit.startswith("unknown"):
                flags.append({"external_ref": ref, "flag": f"area unit {unit}; area left out"})
            city = (f.get("city") or "").strip()
            by_geom[key] = {**item, "geometry": geom, "polygon_ha": round(geom_ha, 3), "area_ha": ha,
                            "area_unit": unit, "harvest": harvest.isoformat() if harvest else None,
                            "sowing_type": SOWING_TYPES.get(str(f.get("sowing_type") or "").strip().lower()),
                            "lgd": {k: v for k, v in {"state": state,
                                                      "district": DISTRICTS.get((state, city)),
                                                      "village": city if city and city != "NA" else None}.items()
                                    if v}}
    return {"parcels": list(by_geom.values()), "excluded": excluded, "flags": flags}


def register(items: list[dict], store, tenant: str = TENANT, registered_by: str = REGISTERED_BY) -> list[dict]:
    out = []
    for it in items:
        req = RegistrationRequest(
            tenant=tenant, registered_by=registered_by, external_ref=it["external_ref"], geometry=it["geometry"], area_ha=it["area_ha"],
            declared_crop=it["crop"], declared_sowing=_day(it["sowing"]), declared_harvest=_day(it["harvest"]),
            sowing_type=it["sowing_type"], lgd=it["lgd"], source="farmer")
        res = register_parcel(req, store).parcel
        v = res.verdicts
        out.append({"external_ref": it["external_ref"], "parcel_id": res.parcel_id, "status": res.status,
                    "pixel_class": res.pixel_class, "viability": (v.get("viability") or {}).get("outcome"),
                    "interior_pixels": (v.get("geometry") or {}).get("interior_pixels"),
                    "state": it["lgd"].get("state"), "village": it["lgd"].get("village"), "crop": it["crop"],
                    "label_source": it["label_source"], "sowing": it["sowing"], "harvest": it["harvest"],
                    "polygon_ha": it["polygon_ha"], "area_ha": round(it["area_ha"], 3) if it["area_ha"] else None,
                    "area_unit": it["area_unit"], "duplicates": len(it.get("duplicates", []))})
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    ap.add_argument("--as-of", default=date.today().isoformat())
    ap.add_argument("--all", action="store_true", help="every usable farm, not only the pilot set")
    ap.add_argument("--tenant", default=TENANT)
    ap.add_argument("--registered-by", default=REGISTERED_BY)
    ap.add_argument("--commit", action="store_true", help="write to the configured store (default: dry run)")
    ap.add_argument("--manifest", type=Path, default=HERE / "out" / "manifest.json")
    args = ap.parse_args(argv)

    p = plan(args.source, date.fromisoformat(args.as_of), pilot_only=not args.all)
    if args.commit:
        sitepaths.load_env()
        store = storage_from_env()
    else:
        store = memory_storage()
    rows = register(p["parcels"], store, args.tenant, args.registered_by)

    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest = {"as_of": args.as_of, "tenant": args.tenant, "registered_by": args.registered_by, "committed": args.commit,
                "set": "all" if args.all else "pilot", "registered": rows,
                "excluded": p["excluded"], "flags": p["flags"]}
    args.manifest.write_text(json.dumps(manifest, indent=1, default=str), encoding="utf-8")

    print(f"{'COMMITTED' if args.commit else 'DRY RUN'}: {len(rows)} parcels, "
          f"{len(p['excluded'])} excluded, {len(p['flags'])} flags -> {args.manifest}")
    for r in rows:
        print(f"  {r['state'][:10]:10} {r['village'] or '':16} {r['crop']:10} {r['label_source']:6} "
              f"sow {r['sowing']} harv {r['harvest'] or '-':10} {r['polygon_ha']:6.2f} ha "
              f"[{r['area_unit']}] px {r['interior_pixels']} -> {r['status']}/{r['pixel_class']}"
              f"{'  dup x' + str(r['duplicates']) if r['duplicates'] else ''}")
    for e in p["excluded"]:
        print(f"  EXCLUDED {e['state']}/{e['crop']} {e.get('city')}: {e['reason']}")
    for f in p["flags"]:
        print(f"  FLAG {f['external_ref']}: {f['flag']}")


if __name__ == "__main__":
    main()
