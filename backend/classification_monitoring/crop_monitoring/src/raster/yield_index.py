"""District-anchored relative yield (plan §5.6, Stage 1).

No field yield records exist yet, so nothing here pretends to be calibrated:

    yield_index = field reproductive-window canopy integral
                  / median of same-crop fields in the village
    yield_t_ha  = official district average yield x yield_index   (only when a
                  district figure is supplied; otherwise the index alone)

The P10-P90 band combines the year-to-year spread of the district average with
the index uncertainty. Every output says "Estimate anchored to district
average; not field-calibrated". The old 0.45 t/ha lint constant, the peers
ranking within one run, and the median-of-three rule are gone.

Stage 2 (once >= 30 client records per crop): `calibrate` fits
yield = a + b * integral + c * stress severity, and the label changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

import numpy as np

# Days after sowing over which canopy most decides yield. Per crop it comes from the
# Knowledge Library (yield_prior.reproductive_das, read by EngineKnowledge.yield_window);
# this generic span is only for a crop whose pack gives none.
DEFAULT_WINDOW = (40, 110)
MIN_PEERS = 8
INDEX_CV_FLOOR = 0.10
DEFAULT_DISTRICT_CV = 0.25    # used only when the district series has < 3 years
STRESS_PENALTY_PER_SEVERITY = 0.02
MAX_STRESS_PENALTY = 0.35
LABEL_STAGE1 = "Estimate anchored to district average; not field-calibrated."


def canopy_integral(days: list[date], ndvi: np.ndarray, sowing: date, crop: str,
                    as_of: date, reference_value=None,
                    window: Optional[tuple[int, int]] = None) -> tuple[float, float]:
    """(integral over the window, fraction of the window already observed).

    ``window`` is the crop's reproductive DAS span (EngineKnowledge.yield_window);
    without one the generic DEFAULT_WINDOW is used. The part of the window still in
    the future is filled from the crop reference (cohort median) if given, so an
    in-season figure is a forecast whose observed share is reported with it.
    """
    lo, hi = window or DEFAULT_WINDOW
    total, seen = 0.0, 0
    for das in range(lo, hi + 1):
        d = sowing + timedelta(days=das)
        k = (d - days[0]).days
        if d <= as_of and 0 <= k < len(ndvi) and np.isfinite(ndvi[k]):
            total += float(ndvi[k])
            seen += 1
        elif reference_value is not None:
            v = reference_value(das)
            if np.isfinite(v):
                total += float(v)
    return total, seen / float(hi - lo + 1)


@dataclass
class DistrictYield:
    crop: str
    mean_t_ha: float
    cv: float
    years: list[int]
    source: str


def district_yield(rows: list[dict], crop: str) -> Optional[DistrictYield]:
    """From official rows {crop, year, yield_t_ha, source}; last 5 years."""
    mine = sorted((r for r in rows if r.get("crop") == crop and r.get("yield_t_ha")),
                  key=lambda r: r["year"])[-5:]
    if not mine:
        return None
    vals = np.array([float(r["yield_t_ha"]) for r in mine])
    cv = float(vals.std() / vals.mean()) if len(vals) >= 3 and vals.mean() > 0 else DEFAULT_DISTRICT_CV
    return DistrictYield(crop, float(vals.mean()), cv, [int(r["year"]) for r in mine],
                         "; ".join(sorted({str(r.get("source", "")) for r in mine})))


def estimate(integral: float, observed_share: float, peer_integrals: list[float],
             severity: float, district: Optional[DistrictYield]) -> dict:
    peers = [p for p in peer_integrals if np.isfinite(p) and p > 0]
    if len(peers) < MIN_PEERS or not np.isfinite(integral):
        return {"basis": "insufficient_peers", "yield_index": None, "yield_t_ha": None,
                "note": f"Fewer than {MIN_PEERS} same-crop fields with a canopy integral; no index."}
    med = float(np.median(peers))
    raw_index = integral / med if med > 0 else np.nan
    penalty = min(MAX_STRESS_PENALTY, STRESS_PENALTY_PER_SEVERITY * max(severity, 0.0))
    index = raw_index * (1.0 - penalty)
    peer_cv = float(np.median(np.abs(np.array(peers) - med)) * 1.4826 / med) if med > 0 else 0.3
    # Unobserved window share widens the band: it is forecast from the cohort.
    index_cv = max(INDEX_CV_FLOOR, peer_cv * 0.5) * (1.0 + (1.0 - observed_share))
    out = {
        "basis": "district_anchored" if district else "index_only",
        "yield_index": round(float(index), 3),
        "index_p10": round(float(index * (1 - 1.2816 * index_cv)), 3),
        "index_p90": round(float(index * (1 + 1.2816 * index_cv)), 3),
        "observed_window_share": round(float(observed_share), 2),
        "stress_penalty": round(float(penalty), 3),
        "peers": len(peers),
        "label": LABEL_STAGE1,
    }
    if district:
        cv = float(np.hypot(district.cv, index_cv))
        point = district.mean_t_ha * index
        out.update({
            "yield_t_ha": round(point, 3),
            "yield_p10": round(max(0.0, point * (1 - 1.2816 * cv)), 3),
            "yield_p90": round(point * (1 + 1.2816 * cv), 3),
            "baseline_t_ha": round(district.mean_t_ha, 3),
            "baseline_source": district.source,
            "baseline_years": district.years,
        })
    else:
        out.update({"yield_t_ha": None, "note": "No official district yield supplied; index only."})
    return out


REFERENCE_INDEX_CV = 0.20      # a template curve is a looser yardstick than a cohort of real fields
LABEL_REFERENCE = ("Relative to the crop's reference curve at this field's own timing; "
                   "not field-calibrated. Becomes a peer index once enough same-crop fields are monitored.")


def reference_estimate(days: list[date], ndvi: np.ndarray, sowing: date, crop: str, as_of: date,
                       reference_value, stretch: float, severity: float,
                       district: Optional[DistrictYield],
                       window: Optional[tuple[int, int]] = None) -> dict:
    """Yield index for a field without enough peers: its reproductive-window canopy against the
    crop reference curve run at the field's fitted timing (window scaled by ``stretch``).
    The unobserved part of the window is forecast from the reference, and the band says so."""
    lo, hi = window or DEFAULT_WINDOW
    lo, hi = int(round(lo * stretch)), int(round(hi * stretch))
    field_total = ref_total = 0.0
    seen = 0
    for das in range(lo, hi + 1):
        rv = reference_value(das)
        if not np.isfinite(rv):
            continue
        ref_total += float(rv)
        d = sowing + timedelta(days=das)
        k = (d - days[0]).days
        if d <= as_of and 0 <= k < len(ndvi) and np.isfinite(ndvi[k]):
            field_total += float(ndvi[k])
            seen += 1
        else:
            field_total += float(rv)
    if ref_total <= 0:
        return {"basis": "insufficient_peers", "yield_index": None, "yield_t_ha": None,
                "note": "No reference curve for this crop; no index."}
    observed = seen / float(hi - lo + 1)
    penalty = min(MAX_STRESS_PENALTY, STRESS_PENALTY_PER_SEVERITY * max(severity, 0.0))
    index = field_total / ref_total * (1.0 - penalty)
    index_cv = REFERENCE_INDEX_CV * (1.0 + (1.0 - observed))
    out = {
        "basis": "reference_curve",
        "yield_index": round(float(index), 3),
        "index_p10": round(float(index * (1 - 1.2816 * index_cv)), 3),
        "index_p90": round(float(index * (1 + 1.2816 * index_cv)), 3),
        "observed_window_share": round(float(observed), 2),
        "stress_penalty": round(float(penalty), 3),
        "peers": 0,
        "label": LABEL_REFERENCE,
    }
    if district:
        cv = float(np.hypot(district.cv, index_cv))
        point = district.mean_t_ha * index
        out.update({"yield_t_ha": round(point, 3), "yield_p10": round(max(0.0, point * (1 - 1.2816 * cv)), 3),
                    "yield_p90": round(point * (1 + 1.2816 * cv), 3), "baseline_t_ha": round(district.mean_t_ha, 3),
                    "baseline_source": district.source, "baseline_years": district.years})
    else:
        out.update({"yield_t_ha": None, "note": "No official district yield for this crop and district; index only."})
    return out


def calibrate(records: list[dict], min_records: int = 30) -> Optional[dict]:
    """Stage 2: ordinary least squares on client records
    {integral, severity, yield_t_ha}. None until min_records exist."""
    rows = [r for r in records if all(r.get(k) is not None for k in ("integral", "severity", "yield_t_ha"))]
    if len(rows) < min_records:
        return None
    X = np.column_stack([np.ones(len(rows)), [r["integral"] for r in rows], [r["severity"] for r in rows]])
    y = np.array([r["yield_t_ha"] for r in rows], float)
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ coef
    return {"coef": coef.tolist(), "residual_sd": float(resid.std(ddof=3)), "n": len(rows)}


# --------------------------------------------------------------------------- S7
# Radiation-use (Monteith) line: a second, independent yield estimate.
#
#   biomass (g/m2) = sum over the season of fAPAR(day) x PAR(day) x RUE
#   yield (t/ha)   = biomass x harvest index / 100
#
# fAPAR from NDVI by the linear fit for Sahelian crops of Begue et al. (1996,
# JGR), fAPAR = 1.27 NDVI - 0.19, clipped to [0, 0.95]: zero near bare-soil
# NDVI (0.15), and the ~1.25 slope radiative-transfer models predict. RUE
# (g dry matter per MJ intercepted PAR) and the harvest index come from the
# crop's pack (physiology block); the product the index refers to (lint for
# cotton, pods for groundnut) is the pack's harvest_product. PAR is the run's
# village weather (ERA5 shortwave x 0.48, or the Hargreaves estimate).
# Water: RUE is scaled each day by the CASA water scalar (Potter et al. 1993),
# W = 0.5 + 0.5 x actual ET / crop water demand, from the village soil-water
# bucket (S14). Without it the line is the unstressed potential, far above
# rainfed yields. Fields with irrigation evidence use W = 1.
FAPAR_SLOPE = 1.27
FAPAR_INTERCEPT = -0.19
FAPAR_MAX = 0.95
RUE_CV = 0.25                  # template RUE and harvest index: +/- 25 % (literature spread)
LABEL_RUE = ("Attainable yield for this season's light and water (canopy light capture x pack RUE x "
             "harvest index). Not an expected harvest: on the Dec 2026 test farms it ran 1.9-2.6x the "
             "national average yield. Not field-calibrated.")
# P8 check (Dec 2026, 18 test farms): with template RUE the line is the water-limited attainable
# yield, 1.9-2.6x the packs' national averages for cotton, groundnut, maize and rice. It stays out
# of the published median (combine) until Stage 2 calibration on >= 30 farm yields per crop and zone.
RUE_IN_PUBLISHED_MEDIAN = False


def fapar_from_ndvi(ndvi):
    return np.clip(FAPAR_SLOPE * np.asarray(ndvi, float) + FAPAR_INTERCEPT, 0.0, FAPAR_MAX)


def rue_estimate(days: list[date], ndvi: np.ndarray, sowing: date, as_of: date,
                 par_by_day: dict, reference_value, season_days: float,
                 rue: Optional[float], harvest_index: Optional[float], product: Optional[str] = None,
                 harvest_day: Optional[date] = None, water_by_day: Optional[dict] = None) -> dict:
    """Season yield from intercepted radiation (S7).

    Observed days use the field's smoothed daily NDVI and that day's PAR. Days still
    ahead (in season) use the crop reference at the field's timing and the season's
    mean PAR so far: the estimate is then a forecast, its observed share is reported
    and the band widens. Stops at the observed harvest when there is one."""
    if not rue or not harvest_index:
        return {"basis": "not_available", "yield_t_ha": None,
                "note": "No RUE or harvest index for this crop in the Knowledge Library."}
    n = max(int(round(season_days)), 1)
    end = sowing + timedelta(days=n)
    if harvest_day is not None and sowing < harvest_day < end:
        end = harvest_day
    seen_par = [float(par_by_day[d]) for d in par_by_day
                if sowing <= d <= min(as_of, end) and par_by_day[d] is not None and np.isfinite(par_by_day[d])]
    mean_par = float(np.mean(seen_par)) if seen_par else None
    water_by_day = water_by_day or {}
    seen_w = [float(water_by_day[d]) for d in water_by_day if sowing <= d <= min(as_of, end)]
    mean_w = float(np.mean(seen_w)) if seen_w else 1.0
    ipar = 0.0
    seen = total = 0
    d = sowing
    while d < end:
        total += 1
        k = (d - days[0]).days
        par = par_by_day.get(d)
        observed = d <= as_of and 0 <= k < len(ndvi) and np.isfinite(ndvi[k])
        w = float(water_by_day.get(d, mean_w))
        if observed and par is not None and np.isfinite(par):
            ipar += float(fapar_from_ndvi(ndvi[k])) * float(par) * w
            seen += 1
        else:
            v = reference_value((d - sowing).days) if reference_value is not None else np.nan
            p = par if (par is not None and np.isfinite(par)) else mean_par
            if p is None or not np.isfinite(v):
                d += timedelta(days=1)
                continue
            ipar += float(fapar_from_ndvi(v)) * float(p) * w
        d += timedelta(days=1)
    if seen == 0:
        return {"basis": "not_available", "yield_t_ha": None,
                "note": "No observed canopy with weather in the season yet."}
    share = seen / float(total)
    biomass = ipar * float(rue) / 100.0                     # g/m2 -> t/ha
    point = biomass * float(harvest_index)
    cv = RUE_CV * (1.0 + (1.0 - share))
    return {
        "basis": "radiation_use", "kind": "attainable", "yield_t_ha": round(point, 3),
        "yield_p10": round(max(0.0, point * (1 - 1.2816 * cv)), 3),
        "yield_p90": round(point * (1 + 1.2816 * cv), 3),
        "biomass_t_ha": round(biomass, 2), "intercepted_par_mj": round(ipar, 1),
        "water_scalar_mean": round(mean_w, 2) if water_by_day else None,
        "rue_g_per_mj": float(rue), "harvest_index": float(harvest_index), "product": product,
        "observed_season_share": round(share, 2), "season_end": end.isoformat(),
        "label": LABEL_RUE,
    }


def combine(anchored: dict, rue: dict) -> Optional[dict]:
    """Published median of the two lines when both give t/ha (S7). The band holds both
    bands and widens by half their gap: disagreement is shown, never averaged away."""
    a, b = anchored.get("yield_t_ha"), (rue or {}).get("yield_t_ha")
    if a is None or b is None or (rue or {}).get("kind") == "attainable" and not RUE_IN_PUBLISHED_MEDIAN:
        return None
    point = (a + b) / 2.0
    lo = min(anchored.get("yield_p10", a), rue.get("yield_p10", b))
    hi = max(anchored.get("yield_p90", a), rue.get("yield_p90", b))
    gap = abs(a - b)
    return {"yield_t_ha": round(point, 3), "yield_p10": round(max(0.0, lo - gap / 2.0), 3),
            "yield_p90": round(hi + gap / 2.0, 3), "estimators": [anchored.get("basis"), "radiation_use"],
            "disagreement_pct": round(100.0 * gap / point, 1) if point > 0 else None,
            "label": "Median of the anchored and radiation-use estimates; not field-calibrated."}
