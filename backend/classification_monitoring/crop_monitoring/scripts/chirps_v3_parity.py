"""S10: CHIRPS v2 vs v3 parity on monsoon onset (docs/deep-research-report-reviewed.md section 6.2).

For a sample of cached village grids, pull daily rain (village box + 10 km, mean) for Jun-Sep
from CHIRPS v2 (UCSB-CHG/CHIRPS/DAILY) and v3 (UCSB-CHC/CHIRPS/V3/DAILY_SAT) and compare the
monsoon onset the engine's rule finds (sowing.monsoon_onset, default rule). Pass: every onset
within 3 days. Also reports the Jun-Sep totals.

Run from crop_monitoring/:  python scripts/chirps_v3_parity.py [n_villages] [out.json]
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import src._bootstrap  # noqa: E402,F401
from src.raster.fetch import _ee, cache_root  # noqa: E402
from src.raster.grid import Grid  # noqa: E402
from src.raster.sowing import monsoon_onset  # noqa: E402

V2, V3 = "UCSB-CHG/CHIRPS/DAILY", "UCSB-CHC/CHIRPS/V3/DAILY_SAT"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 8
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("chirps_v3_parity.json")


def daily(ee, cid, region, year):
    col = ee.ImageCollection(cid).filterDate(f"{year}-06-01", f"{year}-10-01").select("precipitation")
    fc = col.map(lambda i: ee.Feature(None, {"d": i.date().format("YYYY-MM-dd"),
                                             "r": i.reduceRegion(ee.Reducer.mean(), region, 5000).get("precipitation")}))
    out = {}
    for f in fc.getInfo().get("features", []):
        p = f.get("properties") or {}
        if p.get("r") is not None:
            out[date.fromisoformat(p["d"])] = float(p["r"])
    return out


def grids(n):
    seen, out = set(), []
    for g in sorted(cache_root().glob("*/grid.json")):
        d = json.loads(g.read_text(encoding="utf-8"))
        grid = Grid(**{k: d[k] for k in ("epsg", "x0", "y0", "width", "height", "res")})
        lon0, lat0, lon1, lat1 = grid.lonlat_bounds()
        key = (round((lat0 + lat1) / 2, 0), round((lon0 + lon1) / 2, 0))     # one per ~1 degree cell
        if key in seen:
            continue
        seen.add(key)
        out.append((g.parent.name, (lon0, lat0, lon1, lat1)))
        if len(out) >= n:
            break
    return out


def main():
    ee = _ee()
    rows = []
    for name, (lon0, lat0, lon1, lat1) in grids(N):
        region = ee.Geometry.Rectangle([lon0, lat0, lon1, lat1]).buffer(10_000)
        for year in (2025, 2026):
            r2, r3 = daily(ee, V2, region, year), daily(ee, V3, region, year)
            o2, o3 = monsoon_onset(r2, year).date, monsoon_onset(r3, year).date
            diff = (o3 - o2).days if o2 and o3 else None
            rows.append({"grid": name, "lat": round((lat0 + lat1) / 2, 3), "lon": round((lon0 + lon1) / 2, 3),
                         "year": year, "onset_v2": o2.isoformat() if o2 else None,
                         "onset_v3": o3.isoformat() if o3 else None, "diff_days": diff,
                         "total_v2_mm": round(sum(r2.values()), 1), "total_v3_mm": round(sum(r3.values()), 1)})
            print(rows[-1], flush=True)
    diffs = [abs(r["diff_days"]) for r in rows if r["diff_days"] is not None]
    both_none = sum(1 for r in rows if r["onset_v2"] is None and r["onset_v3"] is None)
    one_none = sum(1 for r in rows if (r["onset_v2"] is None) != (r["onset_v3"] is None))
    summary = {"cases": len(rows), "max_abs_diff_days": max(diffs) if diffs else None,
               "within_3_days": sum(d <= 3 for d in diffs), "compared": len(diffs),
               "onset_missing_in_both": both_none, "onset_missing_in_one": one_none,
               "pass": bool(diffs) and max(diffs) <= 3 and one_none == 0}
    OUT.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2), encoding="utf-8")
    print("SUMMARY", summary)


if __name__ == "__main__":
    main()
