"""P2 / S11: calibrate the greenness-only CVI to the old CVI scale and measure the score shift.

Data: the raster engine's Sentinel-2 cache (clear-sky reflectance, 0-1, clouds already NaN),
cut into 5x5-pixel pseudo-parcels (0.25 ha). Per scene, each index is computed per pixel and
averaged over the parcel, as the credit collector does (reduceRegion mean).

    old CVI   = 0.5 NDVI + 0.3 EVI + 0.2 NDMI
    green     = 0.625 NDVI + 0.375 EVI           (same NDVI:EVI ratio, no NDMI)
    new CVI   = a + b * green, a and b chosen so new CVI has the old CVI's mean and spread

Then the real CropPerformanceAnalyzer scoring (_enhanced_health_score, _enhanced_yield_potential)
is run on every parcel series with the old and the new CVI, and the score shift is reported.

Run from backend/:
    python credit_assessment/scripts/calibrate_cvi_green.py classification_monitoring/crop_monitoring/cache credit_assessment/scripts/cvi_green_v2_calibration.json
The fitted a and b go to config.PipelineConfig.CVI_OFFSET and CVI_SCALE (cvi_green_v2, 10 Dec 2026).
"""
from __future__ import annotations

import glob
import json
import os
import random
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, os.getcwd())
import sitepaths  # noqa: F401,E402

from credit_assessment.analysis.performance_analyzer import CropPerformanceAnalyzer  # noqa: E402

CACHE, OUT = Path(sys.argv[1]), Path(sys.argv[2])
BLOCK, MIN_CLEAR_PX, MIN_SCENES, PER_VILLAGE = 5, 20, 8, 60
random.seed(20261210)


def parcel_series(folder: Path) -> dict:
    files = sorted(glob.glob(str(folder / "s2_*.npz")))
    series = defaultdict(list)
    for f in files:
        day = Path(f).stem[3:]
        z = np.load(f)
        b = {k: z[k].astype("float64") for k in ("B2", "B4", "B8", "B11")}
        with np.errstate(all="ignore"):
            ndvi = (b["B8"] - b["B4"]) / (b["B8"] + b["B4"])
            evi = 2.5 * ((b["B8"] - b["B4"]) / (b["B8"] + 6 * b["B4"] - 7.5 * b["B2"] + 1))
            ndmi = (b["B8"] - b["B11"]) / (b["B8"] + b["B11"])
            nirv = ndvi * b["B8"]
        h, w = ndvi.shape
        for i in range(0, h - BLOCK + 1, BLOCK):
            for j in range(0, w - BLOCK + 1, BLOCK):
                sl = (slice(i, i + BLOCK), slice(j, j + BLOCK))
                ok = np.isfinite(ndvi[sl]) & np.isfinite(evi[sl]) & np.isfinite(ndmi[sl])
                if ok.sum() < MIN_CLEAR_PX:
                    continue
                series[(i, j)].append({"date": day, "indices": {
                    "NDVI_mean": float(np.mean(ndvi[sl][ok])), "EVI_mean": float(np.mean(evi[sl][ok])),
                    "NDMI_mean": float(np.mean(ndmi[sl][ok])), "LSWI_mean": float(np.mean(ndmi[sl][ok])),
                    "NIRv_mean": float(np.mean(nirv[sl][ok]))}})
    keep = {k: v for k, v in series.items() if len(v) >= MIN_SCENES}
    keys = sorted(keep)
    random.shuffle(keys)
    return {k: keep[k] for k in keys[:PER_VILLAGE]}


villages = [d for d in sorted(CACHE.iterdir()) if d.is_dir() and glob.glob(str(d / "s2_*.npz"))]
all_series = []
for d in villages:
    for s in parcel_series(d).values():
        all_series.append((d.name, s))
print(f"{len(villages)} villages, {len(all_series)} parcel series", flush=True)

old, green, ndmi_all = [], [], []
for _, s in all_series:
    for sc in s:
        x = sc["indices"]
        old.append(max(0.0, 0.5 * x["NDVI_mean"] + 0.3 * x["EVI_mean"] + 0.2 * x["NDMI_mean"]))
        green.append(0.625 * x["NDVI_mean"] + 0.375 * x["EVI_mean"])
        ndmi_all.append(x["NDMI_mean"])
old, green = np.array(old), np.array(green)
b = float(np.std(old) / np.std(green))
a = float(np.mean(old) - b * np.mean(green))
r = float(np.corrcoef(old, green)[0, 1])
qs = [0.1, 0.25, 0.5, 0.75, 0.9]
print(f"scenes={len(old)}  a={a:.4f}  b={b:.4f}  r(old,green)={r:.4f}")
print("old CVI quantiles      ", np.round(np.quantile(old, qs), 3))
print("new CVI quantiles      ", np.round(np.quantile(np.maximum(0, a + b * green), qs), 3))
print("plain green quantiles  ", np.round(np.quantile(np.maximum(0, green), qs), 3))


class Old(CropPerformanceAnalyzer):
    pass


def make_new(a_: float, b_: float):
    class New(CropPerformanceAnalyzer):
        @staticmethod
        def _extract_multi_index(sorted_scenes):
            cvi, ndvi_vals, dates = [], [], []
            for s in sorted_scenes:
                idx = s.get("indices", {})
                ndvi = float(idx.get("NDVI_mean", idx.get("NDVI", 0.0)))
                evi = float(idx.get("EVI_mean", idx.get("EVI", ndvi)))
                cvi.append(max(0.0, a_ + b_ * (0.625 * ndvi + 0.375 * evi)))
                ndvi_vals.append(max(0.0, ndvi))
                dates.append(s.get("date", ""))
            return cvi, ndvi_vals, dates
    return New


def scores(cls, s):
    an = cls(verbose=False)
    h, det, anomalies = an._enhanced_health_score(s, 150, False)
    y, _ = an._enhanced_yield_potential(s, 150, False, anomalies)
    return h, y, det


rows = []
for variant, cls in (("old", Old), ("new_calibrated", make_new(a, b)), ("new_uncalibrated", make_new(0.0, 1.0))):
    hs, ys, comp = [], [], defaultdict(list)
    for _, s in all_series:
        h, y, det = scores(cls, s)
        hs.append(h)
        ys.append(y)
        for k in ("arc_score", "biomass_score", "stability_score", "momentum_score", "canopy_score"):
            comp[k].append(det.get(k, np.nan))
    rows.append((variant, np.array(hs), np.array(ys), {k: np.array(v) for k, v in comp.items()}))

base_h, base_y = rows[0][1], rows[0][2]
report = {"villages": len(villages), "parcel_series": len(all_series), "scenes": int(len(old)),
          "a": round(a, 4), "b": round(b, 4), "r_old_green": round(r, 4), "variants": {}}
for variant, hs, ys, comp in rows:
    dh, dy = hs - base_h, ys - base_y
    v = {"health_median": round(float(np.median(hs)), 1), "yield_median": round(float(np.median(ys)), 1),
         "health_shift_p10_p50_p90": [round(float(q), 2) for q in np.quantile(dh, [0.1, 0.5, 0.9])],
         "yield_shift_p10_p50_p90": [round(float(q), 2) for q in np.quantile(dy, [0.1, 0.5, 0.9])],
         "health_abs_shift_gt5_share": round(float(np.mean(np.abs(dh) > 5)), 3),
         "components_median": {k: round(float(np.nanmedian(c)), 2) for k, c in comp.items()},
         "rank_corr_health_vs_old": round(float(np.corrcoef(np.argsort(np.argsort(hs)),
                                                          np.argsort(np.argsort(base_h)))[0, 1]), 4)}
    report["variants"][variant] = v
    print(variant, json.dumps(v))
OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
print("wrote", OUT)
