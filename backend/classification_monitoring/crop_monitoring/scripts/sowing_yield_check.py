"""P8 check of the radar sowing cue (S9) and the radiation-use yield line (S7) on engine documents.

Reads engine documents (``diagnose_testing_farms.py`` writes them to ``Testing_farms/out/docs``) and,
for every field whose sowing came from a farm record, compares:

* radar emergence minus the recorded sowing (observed lag) with the lag the engine assumes
  (``sowing.radar_lag``), per crop and per revisit gap;
* the satellite-only sowing estimate with the recorded date: absolute error and P10-P90 coverage
  (the validation-plan metrics, §7);
* the radiation-use yield against the pack's national order of magnitude (default_t_ha), the only
  in-repo yardstick while ``district_yields.csv`` has no rows.

Recorded dates are what the farmer or field staff typed; some are wrong by weeks (the canopy check
corrects them). The report gives both "all records" and "records the canopy agrees with".

    python scripts/sowing_yield_check.py <docs_dir> [--out report.json]
"""
from __future__ import annotations

import argparse
import json
import statistics as stats
import sys
from datetime import date
from pathlib import Path


def _d(s):
    return date.fromisoformat(s[:10]) if s else None


def rows_from_docs(docs: list[Path]) -> list[dict]:
    out, seen = [], set()
    for path in sorted(docs):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for r in doc.get("records") or []:
            s = r.get("sowing") or {}
            ev = r.get("sowing_evidence") or {}
            if s.get("status") != "provided" or not ev:
                continue
            key = (r.get("field_id"), doc.get("season"), str(doc.get("as_of"))[:4])
            if key in seen:                 # the same field in an earlier and a later run: keep the last
                out = [o for o in out if (o["field_id"], o["season"], o["year"]) != key]
            seen.add(key)
            rec = _d(s.get("date"))
            radar = ev.get("radar") or {}
            so = ev.get("satellite_only") or {}
            model = r.get("sowing_model") or {}
            y = r.get("yield") or {}
            ru = y.get("radiation_use") or {}
            row = {
                "doc": path.name, "field_id": r.get("field_id"), "crop": r.get("crop"), "season": doc.get("season"),
                "year": str(doc.get("as_of"))[:4], "recorded": rec.isoformat() if rec else None,
                "canopy_shift_days": model.get("shift_days") if model.get("used") else None,
                "radar_looks": radar.get("looks"), "revisit_days": radar.get("median_revisit_days"),
                "radar_gap_days": radar.get("gap_days"), "radar_lag_assumed": radar.get("lag_days"),
                "radar_lag_observed": (_d(radar["emergence"]) - rec).days if radar.get("emergence") and rec else None,
                "radar_lag_observed_mid": (_d(radar["crossing"]) - rec).days if radar.get("crossing") and rec else None,
                "tracks": radar.get("tracks"),
                "sat_status": so.get("status"),
                "sat_error_days": (_d(so["date"]) - rec).days if so.get("date") and rec else None,
                "sat_covered": (_d(so["p10"]) <= rec <= _d(so["p90"])) if so.get("p10") and so.get("p90") and rec else None,
                "cues": [(c.get("family"), c.get("sowing"), c.get("used")) for c in ev.get("cues") or []],
                "rue_t_ha": ru.get("yield_t_ha"), "rue_product": ru.get("product"),
                "rue_biomass_t_ha": ru.get("biomass_t_ha"), "rue_water_scalar": ru.get("water_scalar_mean"),
                "rue_observed_share": ru.get("observed_season_share"), "yield_index": y.get("yield_index"),
            }
            out.append(row)
    return out


def _summary(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return {"n": len(vals), "median": stats.median(vals), "min": min(vals), "max": max(vals)}


def summarise(rows: list[dict], national: dict) -> dict:
    by_crop: dict[str, dict] = {}
    for crop in sorted({r["crop"] for r in rows}):
        rs = [r for r in rows if r["crop"] == crop]
        agree = [r for r in rs if r["canopy_shift_days"] is None or abs(r["canopy_shift_days"]) < 14]
        lag_err = [r["radar_lag_observed"] - r["radar_lag_assumed"] for r in rs
                   if r["radar_lag_observed"] is not None and r["radar_lag_assumed"] is not None]
        lag_err_agree = [r["radar_lag_observed"] - r["radar_lag_assumed"] for r in agree
                         if r["radar_lag_observed"] is not None and r["radar_lag_assumed"] is not None]
        lag_mid = [r["radar_lag_observed_mid"] - r["radar_lag_assumed"] for r in agree
                   if r.get("radar_lag_observed_mid") is not None and r["radar_lag_assumed"] is not None]
        sat = [abs(r["sat_error_days"]) for r in rs if r["sat_error_days"] is not None]
        cov = [r["sat_covered"] for r in rs if r["sat_covered"] is not None]
        rue = [r["rue_t_ha"] for r in rs if r["rue_t_ha"] is not None]
        by_crop[crop] = {
            "fields": len(rs), "canopy_agrees_with_record": len(agree),
            "radar_looks": _summary([r["radar_looks"] for r in rs]),
            "revisit_days": _summary([r["revisit_days"] for r in rs]),
            "radar_emergence_found": sum(1 for r in rs if r["radar_lag_observed"] is not None),
            "radar_lag_error_days_all": _summary(lag_err),
            "radar_lag_error_days_canopy_agrees": _summary(lag_err_agree),
            "radar_lag_error_days_midpoint_canopy_agrees": _summary(lag_mid),
            "satellite_only_abs_error_days": _summary(sat),
            "satellite_only_p10_p90_coverage": round(sum(cov) / len(cov), 2) if cov else None,
            "satellite_only_status": {s: sum(1 for r in rs if r["sat_status"] == s) for s in {r["sat_status"] for r in rs}},
            "rue_t_ha": _summary(rue), "rue_product": next((r["rue_product"] for r in rs if r["rue_product"]), None),
            "rue_water_scalar": _summary([r["rue_water_scalar"] for r in rs]),
            "national_order_of_magnitude_t_ha": national.get(crop),
        }
    return by_crop


def _national_defaults(crops) -> dict:
    try:
        from fi_core.knowledge import resolve
    except ImportError:
        return {}
    out = {}
    for c in crops:
        try:
            out[c] = ((resolve(c, season="kharif").block("yield_prior") or {}).get("default_t_ha"))
        except Exception:  # noqa: BLE001 - a crop without a pack has no yardstick
            out[c] = None
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("docs_dir")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    rows = rows_from_docs(list(Path(a.docs_dir).glob("*.json")))
    rep = {"fields": len(rows), "by_crop": summarise(rows, _national_defaults({r["crop"] for r in rows})), "rows": rows}
    text = json.dumps(rep, indent=1, default=str)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(json.dumps(rep["by_crop"], indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
