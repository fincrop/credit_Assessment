"""VM0047 v1.1 Appendix 1: control plots, matching and the performance benchmark.

Steps, as the appendix sets them out (A1.4):
  1. Project plots: n >= 30 random equal-size units inside the project area (here 30 m cells,
     one Landsat pixel, inside the registered plot boundaries).
  2. Donor pool: within 100 km of the project, same biome (RESOLVE Ecoregions 2017) and the
     same state (FAO GAUL level 1), outside the project; candidate units of the same size.
     Covariates: the stocking index at three historic times (t-10..-8, t-8..-1, t0).
     k nearest controls per project plot, without replacement, weights 1/distance (Eq. A1).
  3. Match quality: standardized difference of means <= 0.25 for every covariate (Eq. A2);
     if not, k is lowered step by step (the appendix also allows widening the pool by 100 km).
  4-6. Weighted least-squares slopes of SI after the start for controls and project
     (Eqs. A3-A6), Z test (A7), PB (A8); removals then scale by (1 - PB) (Eq. 32).

The selection and match are recorded (coordinates, weights) so a VVB can repeat them.
Layers the appendix also requires but that are not available as open global data here
(tenure classes, tree-planting incentive programmes, registered AFOLU projects, official
jurisdiction maps) are reported as open items, never assumed.
"""
from __future__ import annotations

import logging
import math
import random
import statistics
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple

from esg_carbon import calc
from esg_carbon.checks import ALGORITHM_VERSION, _ensure_ee
from esg_carbon.stocking import DATASET as LANDSAT, WINDOW_MONTHS, ndvi_stack

logger = logging.getLogger(__name__)

N_PROJECT = 30
N_CANDIDATES = 400
K_START = 3
RADIUS_KM = 100
MAX_SDM = 0.25
CELL_M = 30

LIMITATION = (
    "Control plots come from open global layers: RESOLVE biomes for the ecoregion and FAO GAUL 2015 for the "
    "state, which VM0047 asks to take from official government sources. Land tenure, tree-planting incentive "
    "programmes and registered AFOLU project areas are not applied and must be reviewed. The stocking index "
    "is Landsat NDVI, a relative measure; carbon stocks come only from field plots."
)

# Sampler: (geometries, start_year, years, radius_km, n_project, n_candidates, seed) ->
#   {"project": [{"id", "lon", "lat", "si": {year: v}}], "candidates": [...], "_context": {...}}
Sampler = Callable[[List[dict], int, List[int], int, int, int, int], Dict[str, Any]]


# ------------------------------------------------------------------ matching (pure)
def _covariates(si: Dict[str, float], start: int) -> Optional[Tuple[float, float, float]]:
    def mean_in(lo: int, hi: int) -> Optional[float]:
        vals = [v for y, v in si.items() if v is not None and lo <= int(y) - start <= hi]
        return sum(vals) / len(vals) if vals else None

    a, b, c = mean_in(-10, -8), mean_in(-8, -1), si.get(str(start))
    return (a, b, c) if None not in (a, b, c) else None


def _weighted_var(values: List[float], weights: List[float]) -> Tuple[float, float]:
    sw = sum(weights)
    m = sum(v * w for v, w in zip(values, weights)) / sw
    return m, sum(w * (v - m) ** 2 for v, w in zip(values, weights)) / sw


def match(project: List[Dict[str, Any]], candidates: List[Dict[str, Any]], start: int, k: int,
          seed: int = 7) -> Dict[str, Any]:
    """k-nearest matching without replacement on standardized historic SI covariates."""
    proj = [(p, _covariates(p["si"], start)) for p in project]
    proj = [(p, c) for p, c in proj if c]
    cand = [(c, _covariates(c["si"], start)) for c in candidates]
    cand = [(c, v) for c, v in cand if v]
    if not proj or len(cand) < k:
        return {"valid": False, "reason": "not enough plots with the three historic stocking-index values",
                "project_plots": len(proj), "candidates": len(cand)}
    allv = [v for _, v in proj] + [v for _, v in cand]
    sd = [statistics.pstdev([v[i] for v in allv]) or 1.0 for i in range(3)]
    dist = lambda a, b: math.sqrt(sum(((a[i] - b[i]) / sd[i]) ** 2 for i in range(3)))  # noqa: E731
    order = list(range(len(proj)))
    random.Random(seed).shuffle(order)
    used: set = set()
    sets = []
    for i in order:
        p, pv = proj[i]
        ranked = sorted((dist(pv, cv), j) for j, (_, cv) in enumerate(cand) if j not in used)[:k]
        if len(ranked) < k:
            break
        used.update(j for _, j in ranked)
        w = calc.idw_weights([d for d, _ in ranked])
        sets.append({"project": p, "controls": [cand[j][0] for _, j in ranked], "weights": w,
                     "distances": [round(d, 4) for d, _ in ranked]})
    sdm = []
    for i in range(3):
        pvals = [_covariates(s["project"]["si"], start)[i] for s in sets]
        cvals, cw = [], []
        for s in sets:
            for c, w in zip(s["controls"], s["weights"]):
                cvals.append(_covariates(c["si"], start)[i])
                cw.append(w)
        mp, vp = statistics.fmean(pvals), statistics.pvariance(pvals) if len(pvals) > 1 else 0.0
        mc, vc = _weighted_var(cvals, cw)
        sdm.append(round(abs(mp - mc) / math.sqrt((vp + vc) / 2) if vp + vc > 0 else 0.0, 4))
    return {"valid": all(v <= MAX_SDM for v in sdm), "k": k, "sets": sets, "sdm": sdm,
            "project_plots": len(sets), "candidates": len(cand)}


def slopes(sets: List[Dict[str, Any]], start: int) -> Optional[Dict[str, Any]]:
    """Eqs. A3-A6: weighted SI-over-time slopes for controls and project, from t = 0 onwards.
    A matched set enters a year only when the project plot and all its controls have a value."""
    years = sorted({int(y) for s in sets for y in s["project"]["si"] if int(y) >= start})
    tc, yc, wc, tp, yp, wp = [], [], [], [], [], []
    used_years = []
    for y in years:
        ok = [s for s in sets if s["project"]["si"].get(str(y)) is not None
              and all(c["si"].get(str(y)) is not None for c in s["controls"])]
        if not ok:
            continue
        used_years.append(y)
        n = len(ok)
        for s in ok:
            tp.append(y - start); yp.append(s["project"]["si"][str(y)]); wp.append(1.0 / n)
            for c, w in zip(s["controls"], s["weights"]):
                tc.append(y - start); yc.append(c["si"][str(y)]); wc.append(w / n)
    if len(set(tp)) < 2:
        return None
    return {"control": calc.wls_slope(tc, yc, wc), "project": calc.wls_slope(tp, yp, wp), "years": used_years,
            "series": {"project": {str(y): round(statistics.fmean([s["project"]["si"][str(y)] for s in sets
                                                                     if s["project"]["si"].get(str(y)) is not None]), 4)
                                   for y in sorted({int(x) for s in sets for x in s["project"]["si"]})},
                       "control": _control_mean(sets)}}


def _control_mean(sets: List[Dict[str, Any]]) -> Dict[str, float]:
    years = sorted({int(x) for s in sets for c in s["controls"] for x in c["si"]})
    out = {}
    for y in years:
        vals, ws = [], []
        for s in sets:
            for c, w in zip(s["controls"], s["weights"]):
                v = c["si"].get(str(y))
                if v is not None:
                    vals.append(v); ws.append(w)
        if ws:
            out[str(y)] = round(sum(v * w for v, w in zip(vals, ws)) / sum(ws), 4)
    return out


def evaluate(sample: Dict[str, Any], start: int, k: int = K_START) -> Dict[str, Any]:
    """Match (lowering k until the match is valid), then the slopes, Z and PB when years after
    the start exist. Returns the check result."""
    attempts = []
    m = None
    for kk in range(k, 0, -1):
        m = match(sample.get("project") or [], sample.get("candidates") or [], start, kk)
        attempts.append({"k": kk, "valid": m.get("valid"), "sdm": m.get("sdm")})
        if m.get("valid"):
            break
    ctx = sample.get("_context") or {}
    base = {"start_year": start, "attempts": attempts, "context": {k2: v for k2, v in ctx.items() if k2 != "datasets"},
            "project_plots": (m or {}).get("project_plots"), "candidates": (m or {}).get("candidates")}
    if not m or not m.get("sets"):
        return {"verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                "result": {**base, "summary": f"No control match: {(m or {}).get('reason', 'no candidates')}."}}
    record = [{"project": {"id": s["project"]["id"], "lon": s["project"].get("lon"), "lat": s["project"].get("lat")},
               "controls": [{"id": c["id"], "lon": c.get("lon"), "lat": c.get("lat"), "weight": round(w, 4)}
                            for c, w in zip(s["controls"], s["weights"])]} for s in m["sets"]]
    base.update({"k": m["k"], "sdm": m["sdm"], "match_valid": m["valid"], "matched_sets": record,
                 "too_few_project_plots": m["project_plots"] < N_PROJECT})
    if not m["valid"]:
        return {"verdict": "match_not_valid", "risk": "review", "status": "requires_specialist",
                "result": {**base, "summary": f"Control match failed the quality test (SDM {m['sdm']} must all be 0.25 or less, "
                                              "even with k = 1). Widen the donor pool by 100 km or review the covariates."}}
    sl = slopes(m["sets"], start)
    if not sl:
        return {"verdict": "matched_awaiting_years", "risk": "review", "status": "available_unreviewed",
                "result": {**base, "summary": f"{m['project_plots']} project plots matched with k = {m['k']} controls each "
                                              "(match valid). The benchmark needs at least one annual value after the start."}}
    pb = calc.performance_benchmark(sl["control"], sl["project"])
    few = m["project_plots"] < N_PROJECT
    summary = (f"{m['project_plots']} project plots, k = {m['k']} controls each (SDM {', '.join(str(v) for v in m['sdm'])}). "
               f"SI slope: project {sl['project']['slope']:+.4f}/yr, controls {sl['control']['slope']:+.4f}/yr; "
               f"Z = {pb['z']}. PB = {pb['pb']}: {pb['credit_share']:.0%} of the measured stock change is creditable."
               + (" Fewer than 30 project plots: VM0047 needs at least 30." if few else ""))
    return {"verdict": "benchmark_computed", "risk": "review" if few else "low",
            "status": "available_unreviewed",
            "result": {**base, "summary": summary, "slopes": {k2: sl[k2] for k2 in ("control", "project")},
                       "years_used": sl["years"], "series": sl["series"], **pb}}


def run(geoms: List[Tuple[str, dict]], start: int, sampler: Optional[Sampler] = None, seed: int = 7) -> Dict[str, Any]:
    years = list(range(start - 10, date.today().year + 1))
    try:
        sample = (sampler or gee_sample)([g for _, g in geoms], start, years, RADIUS_KM, N_PROJECT, N_CANDIDATES, seed)
    except Exception as exc:  # noqa: BLE001
        logger.exception("benchmark sampling failed")
        return {"check": "performance_benchmark", "title": "Performance benchmark (VM0047 Appendix 1)",
                "verdict": "not_assessed", "risk": "unknown", "status": "not_assessed",
                "result": {"summary": f"Control plots could not be sampled: {str(exc)[:200]}"},
                "provenance": {"algorithm_version": ALGORITHM_VERSION}, "limitation": LIMITATION}
    res = evaluate(sample, start)
    ctx = sample.get("_context") or {}
    return {"check": "performance_benchmark", "title": "Performance benchmark (VM0047 Appendix 1)", **res,
            "provenance": {"datasets": ctx.get("datasets") or [], "algorithm_version": ALGORITHM_VERSION,
                           "method": "Random 30 m cells; kNN on SI at t-10..-8, t-8..-1, t0; SDM <= 0.25; WLS slopes; Z test",
                           "parameters": {"n_project": N_PROJECT, "n_candidates": N_CANDIDATES, "k_start": K_START,
                                          "radius_km": RADIUS_KM, "max_sdm": MAX_SDM, "seed": seed,
                                          "si_window_months": list(WINDOW_MONTHS)}},
            "limitation": LIMITATION}


# ------------------------------------------------------------------ Earth Engine sampling
def gee_sample(geoms: List[dict], start: int, years: List[int], radius_km: int, n_project: int, n_candidates: int,
               seed: int) -> Dict[str, Any]:
    import ee

    _ensure_ee()
    project = ee.FeatureCollection([ee.Feature(ee.Geometry(g)) for g in geoms]).union(1).geometry()
    centre = project.centroid(1)
    circle = centre.buffer(radius_km * 1000)
    eco = ee.FeatureCollection("RESOLVE/ECOREGIONS/2017")
    here = ee.Feature(eco.filterBounds(centre).first())
    biome = here.get("BIOME_NUM")
    biome_area = eco.filterBounds(circle).filter(ee.Filter.eq("BIOME_NUM", biome)).union(100).geometry()
    gaul = ee.FeatureCollection("FAO/GAUL/2015/level1")
    state = ee.Feature(gaul.filterBounds(centre).first())
    donor = circle.intersection(biome_area, 100).intersection(state.geometry(), 100).difference(project.buffer(60), 10)
    proj_pts = ee.FeatureCollection.randomPoints(project, n_project, seed, 1)
    cand_pts = ee.FeatureCollection.randomPoints(donor, n_candidates, seed + 1, 50)
    stack = ndvi_stack(circle, years, WINDOW_MONTHS)

    def cells(fc, prefix):
        return fc.map(lambda f: ee.Feature(f.geometry().buffer(CELL_M / 2).bounds(1),
                                           {"lon": f.geometry().coordinates().get(0),
                                            "lat": f.geometry().coordinates().get(1)}))

    def read(fc):
        return stack.reduceRegions(collection=fc, reducer=ee.Reducer.mean(), scale=30).getInfo().get("features", [])

    info = ee.Dictionary({"biome": here.get("BIOME_NAME"), "ecoregion": here.get("ECO_NAME"),
                          "state": state.get("ADM1_NAME")}).getInfo()

    def rows(feats, prefix):
        out = []
        for i, f in enumerate(feats):
            p = f.get("properties", {})
            out.append({"id": f"{prefix}{i}", "lon": p.get("lon"), "lat": p.get("lat"),
                        "si": {str(y): p[f"y{y}"] for y in years if p.get(f"y{y}") is not None}})
        return out

    return {"project": rows(read(cells(proj_pts, "p")), "p"), "candidates": rows(read(cells(cand_pts, "c")), "c"),
            "_context": {**info, "radius_km": radius_km, "datasets": [
                {**LANDSAT, "role": f"stocking index, months {WINDOW_MONTHS[0]}-{WINDOW_MONTHS[1]}"},
                {"id": "RESOLVE/ECOREGIONS/2017", "name": "RESOLVE Ecoregions 2017", "role": "same biome as the project"},
                {"id": "FAO/GAUL/2015/level1", "name": "FAO GAUL 2015 level 1", "role": "same state as the project"}]}}
