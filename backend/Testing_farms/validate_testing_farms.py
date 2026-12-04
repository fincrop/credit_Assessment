"""Check the stored Farm Monitoring results of the test-farm parcels against what the farmer declared.

    python Testing_farms/validate_testing_farms.py [--run Testing_farms/out/run_2026-12-01.json]

Per parcel: crop check, sowing (declared vs model p10-p90 and fitted establishment),
stage against days after sowing, harvest window vs declared harvest, imagery coverage,
stress looks, alerts, weather and which knowledge level answered. Every rule that
fails becomes a flag. Writes Testing_farms/out/validation.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sitepaths  # noqa: E402

EARLY_STAGES = {"emergence", "germination", "establishment", "vegetative", "tillering", "squaring"}
END_STAGES = {"maturity", "harvest", "harvested", "picking", "boll_opening", "senescence", "fallow", "post_harvest"}


def _d(x):
    try:
        return date.fromisoformat(str(x)[:10]) if x else None
    except ValueError:
        return None


def check(p, st, run_row, alerts, rasters) -> dict:
    flags = []
    sow = p.declared_sowing
    harv = p.declared_harvest
    row = {"parcel_id": p.parcel_id, "external_ref": p.external_ref, "state": p.lgd.state,
           "village": p.lgd.village, "crop": p.declared_crop, "pixel_class": p.pixel_class,
           "declared_sowing": str(sow) if sow else None, "declared_harvest": str(harv) if harv else None}
    if st is None:
        row["result"] = "no state"
        row["skipped"] = (run_row or {}).get("skipped")
        row["flags"] = [f"no result: {row['skipped'] or 'not run'}"]
        return row
    row.update({"as_of": str(st.as_of), "season": st.season, "engine_status": (run_row or {}).get("status"),
                "crop_observed": st.crop_observed, "stage": st.stage, "das": st.das,
                "sowing_p10": str(st.sowing_p10) if st.sowing_p10 else None,
                "sowing_p50": str(st.sowing_p50) if st.sowing_p50 else None,
                "sowing_p90": str(st.sowing_p90) if st.sowing_p90 else None,
                "harvest_start": str(st.harvest_start) if st.harvest_start else None,
                "harvest_end": str(st.harvest_end) if st.harvest_end else None,
                "picks": [(k.get("pick"), k.get("expected"), k.get("status")) for k in st.picks],
                "stress_class": st.stress_class, "low_resolution": st.low_resolution,
                "last_clear": str(st.last_clear_observation) if st.last_clear_observation else None,
                "harvest_observed": str(st.harvest_observed) if getattr(st, "harvest_observed", None) else None,
                "sowing_model": st.sowing_model,
                "knowledge": {"matched_by": st.knowledge.get("matched_by"),
                              **{k: ((st.knowledge.get("crops") or {}).get(p.declared_crop) or {}).get(k)
                                 for k in ("readiness", "season", "scopes")}},
                "yield": st.yield_estimate})
    looks = st.looks or []
    row["looks"] = len(looks)
    row["look_classes"] = dict(Counter(lk.get("class") for lk in looks))
    row["weather"] = {"source": st.weather.get("source"), **(st.weather.get("totals") or {})}
    row["alerts"] = dict(Counter(a.type for a in alerts))
    row["rasters"] = len(rasters)

    stage = (st.stage or "").lower()
    # --- crop check
    if row["engine_status"] and row["engine_status"] not in ("confirmed", "provisional"):
        flags.append(f"crop check: engine status '{row['engine_status']}'"
                     + (f", looks like {st.crop_observed}" if st.crop_observed else ""))
    elif st.crop_observed and st.crop_observed.lower() != (p.declared_crop or "").lower():
        flags.append(f"crop check: declared {p.declared_crop}, observed {st.crop_observed}")
    # --- sowing: the p10-p90 range only echoes a farm-record date, so judge the
    # model's own timing fit (establishment shift and season stretch) instead.
    sm = st.sowing_model or {}
    if sm:
        row["fit"] = {k: sm.get(k) for k in ("date", "shift_days", "stretch", "rmse", "used", "reason",
                                             "transplanted_on", "nursery_days", "declared_check") if k in sm}
        if sm.get("used") is False:
            flags.append(f"timing fit not used ({sm.get('reason') or 'poor fit'}; rmse {sm.get('rmse')})")
        chk = sm.get("declared_check") or {}
        row["sowing_check"] = chk
        if chk.get("status") == "corrected":
            flags.append(f"sowing corrected: declared {chk['declared']}, canopy says {chk['observed']} ({chk['days']:+d} d)")
        if isinstance(sm.get("stretch"), (int, float)) and not (0.8 < sm["stretch"] < 1.5):
            flags.append(f"season stretch {sm['stretch']} at the edge of the allowed range")
    elif sow and stage != "no_crop_seen":
        flags.append("sowing: no timing fit (" + str((run_row or {}).get('status')) + ")")
    stage = (st.stage or "").lower()
    # --- stage vs time
    if not stage:
        flags.append("stage: none")
    elif stage == "no_crop_seen":
        flags.append(f"no crop cycle seen at {st.das} days after the declared {p.declared_crop} sowing")
    elif harv and st.as_of > harv and stage in EARLY_STAGES:
        flags.append(f"stage: '{st.stage}' after the declared harvest {harv}")
    elif st.das is not None and st.das > 100 and stage in {"emergence", "germination", "establishment"}:
        flags.append(f"stage: '{st.stage}' at {st.das} days after sowing")
    # --- harvest: declared vs the harvest seen in the imagery, then vs the model window
    if st.harvest_observed and st.harvest_start and st.harvest_end and not (
            st.harvest_start - timedelta(days=5) <= st.harvest_observed <= st.harvest_end + timedelta(days=5)):
        flags.append(f"harvest seen {st.harvest_observed} outside model window {st.harvest_start}..{st.harvest_end}")
    if harv and st.harvest_observed and abs((harv - st.harvest_observed).days) > 20:
        flags.append(f"harvest: declared {harv}, seen {st.harvest_observed} ({(harv - st.harvest_observed).days:+d} d)")
    if harv and st.harvest_start and st.harvest_end:
        if harv < st.harvest_start:
            flags.append(f"harvest: declared {harv} is {(st.harvest_start - harv).days} d before model window {st.harvest_start}..{st.harvest_end}")
        elif harv > st.harvest_end:
            flags.append(f"harvest: declared {harv} is {(harv - st.harvest_end).days} d after model window {st.harvest_start}..{st.harvest_end}")
    elif not st.harvest_start and stage != "no_crop_seen":
        flags.append("harvest: no window")
    # --- data
    if not looks:
        flags.append("imagery: no scored looks")
    if st.last_clear_observation and (st.as_of - st.last_clear_observation).days > 20:
        flags.append(f"imagery: last clear look {st.last_clear_observation}, {(st.as_of - st.last_clear_observation).days} d before as-of")
    if p.pixel_class == "village_context" and st.stress_class:
        flags.append("small plot carries a parcel stress class")
    if not st.weather.get("source"):
        flags.append("weather: none")
    if row["knowledge"].get("readiness") in (None, "L0"):
        flags.append(f"knowledge: readiness {row['knowledge'].get('readiness')} for {p.declared_crop}")
    row["flags"] = flags
    return row


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=Path)
    ap.add_argument("--tenant", default="default")
    ap.add_argument("--out", type=Path, default=HERE / "out" / "validation.json")
    args = ap.parse_args(argv)
    sitepaths.load_env()
    from fi_platform.storage import storage_from_env

    store = storage_from_env()
    run_rows = {}
    if args.run and args.run.is_file():
        run_rows = {r["parcel_id"]: r for r in json.loads(args.run.read_text(encoding="utf-8"))["parcels"]}
    parcels = [p for p in store.parcels.for_tenant(args.tenant, status="active", limit=1000)
               if (p.external_ref or "").startswith("tf:")]
    rows = []
    for p in sorted(parcels, key=lambda q: (q.declared_crop or "", q.lgd.state or "", q.lgd.village or "")):
        st = store.states.latest(p.parcel_id)
        rows.append(check(p, st, run_rows.get(p.parcel_id), store.alerts.for_parcel(p.parcel_id),
                          store.rasters.for_parcel(p.parcel_id) if hasattr(store, "rasters") else []))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")
    for r in rows:
        print(f"\n{r['crop']} | {r['state']} {r['village']} | {r['pixel_class']} | sow {r['declared_sowing']} harv {r['declared_harvest']}")
        if r.get("as_of"):
            print(f"  as_of {r['as_of']} {r['season']} das {r['das']} status {r['engine_status']} observed {r['crop_observed']} "
                  f"stage {r['stage']} stress {r['stress_class']}")
            print(f"  sowing model {r['sowing_p10']}..{r['sowing_p50']}..{r['sowing_p90']} fit {r.get('fit')}")
            print(f"  harvest window {r['harvest_start']}..{r['harvest_end']} seen {r['harvest_observed']} picks {r['picks']}")
            print(f"  looks {r['looks']} {r['look_classes']} last clear {r['last_clear']} rasters {r['rasters']} alerts {r['alerts']}")
            print(f"  weather {r['weather']} knowledge {r['knowledge']} yield {r['yield']}")
        for f in r["flags"]:
            print(f"  ! {f}")
    print(f"\n{len(rows)} parcels, {sum(1 for r in rows if not r['flags'])} without flags -> {args.out}")


if __name__ == "__main__":
    main()
