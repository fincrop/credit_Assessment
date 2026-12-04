"""Deterministic carbon calculations, with a step-by-step trace.

* ``vm0051_qa3``: VM0051 v1.1 QA3 soil-methane estimate (Eq. 6-8, 29, 31) per
  quantification unit, baseline against project.
* Performance-benchmark maths of VM0047 v1.1 Appendix 1: inverse-distance weights (A1),
  weighted least-squares slopes of the stocking index (A5, A6), the Z test (A7) and the
  benchmark itself (A8), and how removals use it (Eq. 32: x (1 - PB)).

Every result is an indicative estimate for review, never a credit figure: validation and
verification belong to an independent VVB. Inputs and factors are echoed in the trace so
a reviewer can redo each step by hand.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from esg_carbon import frameworks as fw

DISCLAIMER = ("Indicative estimate from the methodology's equations and the stated inputs. Not a credit "
              "figure: validation and verification by an independent VVB decide what is issued.")


# ------------------------------------------------------------------ VM0051 QA3
def _sf_organic(amendments: List[Dict[str, Any]], cf_table: Dict[str, float]) -> Tuple[float, List[str]]:
    """SFo = (1 + sum(ROA_a x CFOA_a)) ^ 0.59 (Eq. 7)."""
    total, notes = 0.0, []
    for a in amendments or []:
        rate = float(a.get("rate_t_ha") or 0)
        kind = str(a.get("type") or "")
        if kind not in cf_table:
            raise ValueError(f"unknown organic amendment type {kind!r}; use one of {sorted(cf_table)}")
        total += rate * cf_table[kind]
        notes.append(f"{rate:g} t/ha {kind} x CFOA {cf_table[kind]:g}")
    return (1 + total) ** 0.59, notes


def _scenario(name: str, s: Dict[str, Any], efc: float, gwp: float, params: Dict[str, Any]) -> Dict[str, Any]:
    sfw_table, sfp_table, cf_table = params["sf_water"], params["sf_preseason"], params["cf_organic"]
    regime, pre = s.get("water_regime"), s.get("preseason")
    if regime not in sfw_table:
        raise ValueError(f"{name}: water_regime must be one of {sorted(sfw_table)}")
    if pre not in sfp_table:
        raise ValueError(f"{name}: preseason must be one of {sorted(sfp_table)}")
    lt = float(s.get("cultivation_days") or 0)
    if not 30 <= lt <= 250:
        raise ValueError(f"{name}: cultivation_days must be between 30 and 250")
    sfw, sfp = float(sfw_table[regime]), float(sfp_table[pre])
    sfo, notes = _sf_organic(s.get("amendments") or [], cf_table)
    ef = efc * sfw * sfp * sfo                                   # Eq. 6, kg CH4/ha/day
    e = ef * lt * 1e-3 * gwp                                     # Eq. 8, t CO2e/ha
    return {"water_regime": regime, "preseason": pre, "cultivation_days": lt, "sf_water": sfw,
            "sf_preseason": sfp, "sf_organic": round(sfo, 4), "amendments": notes,
            "ef_kg_ch4_ha_day": round(ef, 4), "emissions_t_co2e_ha": round(e, 4)}


def vm0051_qa3(units: List[Dict[str, Any]], efc: float, efc_source: str, gwp_ch4: float) -> Dict[str, Any]:
    """Soil-methane reductions under QA3 for each quantification unit, summed per year."""
    params = fw.load("vm0051")["parameters"]
    if not 0.1 <= efc <= 5:
        raise ValueError("efc must be in kg CH4/ha/day (typically 0.5-3)")
    if not 20 <= gwp_ch4 <= 40:
        raise ValueError("gwp_ch4 looks wrong: use the value in the current VCS Standard (e.g. 28)")
    rows, total = [], 0.0
    for u in units:
        area = float(u.get("area_ha") or 0)
        if area <= 0:
            raise ValueError(f"{u.get('name') or 'unit'}: area_ha must be positive")
        b = _scenario("baseline", u["baseline"], efc, gwp_ch4, params)
        p = _scenario("project", u["project"], efc, gwp_ch4, params)
        per_ha = b["emissions_t_co2e_ha"] - p["emissions_t_co2e_ha"]   # Eq. 31 per unit area
        total += per_ha * area
        rows.append({"name": u.get("name"), "area_ha": area, "baseline": b, "project": p,
                     "reduction_t_co2e_ha": round(per_ha, 4), "reduction_t_co2e": round(per_ha * area, 3)})
    small = total <= params["small_project_t_co2e_yr"]
    unc = params["small_project_uncertainty"] if small else None
    net = total * (1 - unc) if unc is not None else None
    return {
        "methodology": "VM0051 v1.1", "approach": "QA3 default emission factors (soil methanogenesis)",
        "inputs": {"efc_kg_ch4_ha_day": efc, "efc_source": efc_source, "gwp_ch4": gwp_ch4},
        "units": rows,
        "gross_reduction_t_co2e": round(total, 3),
        "small_project": small,
        "uncertainty_deduction": unc,
        "net_reduction_t_co2e": round(net, 3) if net is not None else None,
        "notes": [
            "EF = EFc x SFw x SFp x SFo (Eq. 6); SFo = (1 + sum ROA x CFOA)^0.59 (Eq. 7); "
            "E = EF x Lt x 1e-3 x GWP (Eq. 8); reduction = E_baseline - E_project (Eq. 31).",
            ("Up to 60 000 t CO2e a year: IPCC Tier 1 factors allowed and a 15% uncertainty deduction applies (§8.5)."
             if small else "Above 60 000 t CO2e a year: country-specific factors and the Eq. 38 uncertainty "
                           "deduction are required, so no net figure is shown."),
            "Only soil methane is estimated here; N2O, fossil fuel, liming, burning and leakage terms are not included.",
        ],
        "disclaimer": DISCLAIMER,
    }


# ------------------------------------------------------------------ VM0047 performance benchmark
def idw_weights(distances: Sequence[float]) -> List[float]:
    """Eq. A1: weights proportional to the inverse multivariate distance, summing to 1."""
    if not distances:
        return []
    inv = [1.0 / max(d, 1e-12) for d in distances]
    s = sum(inv)
    return [v / s for v in inv]


def wls_slope(t: Sequence[float], y: Sequence[float], w: Optional[Sequence[float]] = None) -> Dict[str, float]:
    """Weighted least-squares slope of y on t (Eqs. A5/A6) with its standard error and p-value."""
    n = len(t)
    if n != len(y) or n < 3:
        raise ValueError("need at least three (t, y) pairs")
    w = list(w) if w is not None else [1.0] * n
    sw = sum(w)
    if sw <= 0:
        raise ValueError("weights must be positive")
    w = [x * n / sw for x in w]                         # normalise to mean 1: SE in data units
    tb = sum(wi * ti for wi, ti in zip(w, t)) / n
    yb = sum(wi * yi for wi, yi in zip(w, y)) / n
    sxx = sum(wi * (ti - tb) ** 2 for wi, ti in zip(w, t))
    if sxx <= 0:
        raise ValueError("time values must vary")
    sxy = sum(wi * (ti - tb) * (yi - yb) for wi, ti, yi in zip(w, t, y))
    slope = sxy / sxx
    intercept = yb - slope * tb
    rss = sum(wi * (yi - intercept - slope * ti) ** 2 for wi, ti, yi in zip(w, t, y))
    se = math.sqrt(rss / (n - 2) / sxx) if n > 2 else float("inf")
    tstat = slope / se if se > 0 else float("inf")
    return {"slope": slope, "se": se, "n": n, "p_value": _two_sided_p(tstat, n - 2)}


def _two_sided_p(tstat: float, df: int) -> float:
    try:
        from scipy import stats

        return float(2 * stats.t.sf(abs(tstat), df))
    except Exception:  # noqa: BLE001 - normal approximation without scipy
        return float(math.erfc(abs(tstat) / math.sqrt(2)))


def performance_benchmark(control: Dict[str, float], project: Dict[str, float], z_crit: float = 1.96) -> Dict[str, Any]:
    """Eqs. A7-A8. ``control`` / ``project`` are ``wls_slope`` results."""
    sc, sp = control["slope"], project["slope"]
    z = (sp - sc) / math.sqrt(control["se"] ** 2 + project["se"] ** 2)
    significant = abs(z) >= z_crit
    if not significant:
        return {"z": round(z, 3), "significant": False, "pb": 1.0, "credit_share": 0.0,
                "note": "Project and control trends are not significantly different (|Z| < 1.96): PB = 1, "
                        "so no removals are credited for this interval (Eq. 32)."}
    sc_used = sc
    note = "PB = control slope / project slope (Eq. A8)."
    if sc <= 0 or control.get("p_value", 0) > 0.05:
        sc_used = 0.0
        note = "Control slope is not significant or not positive, so it is set to 0 (Appendix 1): PB = 0."
    if sp <= 0:
        return {"z": round(z, 3), "significant": True, "pb": 1.0, "credit_share": 0.0,
                "note": "The project trend is not positive: no removals can be credited."}
    pb = min(max(sc_used / sp, 0.0), 1.0)
    return {"z": round(z, 3), "significant": True, "pb": round(pb, 4), "credit_share": round(1 - pb, 4),
            "control_slope_used": sc_used, "note": note}


def removals_with_pb(project_stock_change: float, pb: float, uncertainty: float, leakage: float = 0.0,
                     project_emissions: float = 0.0) -> float:
    """Eq. 32 (area-based, single interval): ΔC_wp x (1 - PB) x (1 - UNC) - leakage - project emissions."""
    return project_stock_change * (1 - pb) * (1 - uncertainty) - leakage - project_emissions
