"""Phase 2: VM0051 rice and VM0047 trees (offline: synthetic radar / index series, fake map statistics)."""
from __future__ import annotations

import math
from datetime import date, timedelta

import pytest
from fastapi import FastAPI

from fi_platform.storage import EsgProject, memory_storage

from esg_carbon import api as esg_api
from esg_carbon import benchmark, calc, frameworks as fw, landcover, rice, service, stocking
from esg_carbon.tests.test_esg_eudr import _asgi, _parcel


# ------------------------------------------------------------------ frameworks
@pytest.mark.parametrize("name,checks", [
    ("vm0051", ["geolocation", "land_history", "residue_burning", "rice_water_regime"]),
    ("vm0047", ["land_history", "performance_benchmark", "stocking_index", "woody_eligibility"]),
])
def test_carbon_checklists_load_and_name_real_checks(name, checks):
    doc = fw.load(name)
    assert doc["status"] == "draft" and doc["version"].startswith("v1.1")
    listed = {f["framework"]: f for f in fw.available()}[name]
    assert listed["checks"] == checks
    assert all(set(checks) <= set(service.ORDER) for _ in [0])
    assert all(r.get("field_task") for r in doc["requirements"] if r["rs"] == "no")


def test_climate_checklist_loads():
    listed = {f["framework"]: f for f in fw.available()}["climate_risk"]
    assert listed["checks"] == ["climate_exposure", "climate_portfolio", "geolocation"]


# ------------------------------------------------------------------ rice radar signature
def _rice_series(start: date, seasons=((0, 120),), step=12, years=1):
    """Synthetic VV/VH: flooded establishment, canopy growth to a peak, harvest drop."""
    out = []
    d = start
    end = start + timedelta(days=365 * years)
    while d < end:
        doy = (d - start).days % 365
        vv, vh = -11.0, -17.0                     # dry bare field
        for s0, length in seasons:
            k = doy - s0
            if 0 <= k < 15:
                vv, vh = -20.0, -24.0             # flooded at establishment
            elif 15 <= k < length:
                growth = min((k - 15) / 60, 1.0)
                vv, vh = -14.0 + 4 * growth, -22.0 + 9 * growth
        out.append((d.isoformat(), vv, vh))
        d += timedelta(days=step)
    return out


def test_two_rice_seasons_a_year_are_detected_with_their_length():
    series = _rice_series(date(2025, 6, 1), seasons=((0, 120), (180, 120)), step=6, years=2)
    out = rice.assess(series, [2025, 2026])
    assert out["verdict"] == "rice_detected"
    assert out["result"]["seasons_per_year"] == {"2025": 2, "2026": 2} and out["result"]["same_seasons_each_year"]
    lts = [s["cultivation_days_estimate"] for s in out["result"]["seasons"] if s["cultivation_days_estimate"]]
    assert lts and all(100 <= v <= 150 for v in lts)


def test_sparse_revisit_never_claims_awd_dry_periods():
    out = rice.assess(_rice_series(date(2025, 6, 1), step=12, years=1))
    assert out["verdict"] == "rice_detected" and out["status"] == "requires_field"
    assert out["result"]["awd_dry_periods_observable"] is False and "too sparse" in out["result"]["summary"]


def test_no_flooding_means_no_rice_signal():
    dry = [((date(2025, 1, 1) + timedelta(days=12 * i)).isoformat(), -11.0, -17.0 + (i % 5)) for i in range(30)]
    assert rice.assess(dry)["verdict"] == "no_rice_signal"
    assert rice.assess(dry[:5])["verdict"] == "not_assessed"


# ------------------------------------------------------------------ land history, woody cover, stocking index
@pytest.mark.parametrize("stats,verdict", [
    ({"plot_ha": 1, "forest2020_ha": 0, "treecover2000_ha": 0, "loss_since_ha": 0}, "no_clearing"),
    ({"plot_ha": 1, "forest2020_ha": 0, "treecover2000_ha": 0.6, "loss_since_ha": 0}, "forest_in_lookback"),
    ({"plot_ha": 1, "forest2020_ha": 0.5, "treecover2000_ha": 0.5, "loss_since_ha": 0.3}, "clearing_in_lookback"),
])
def test_land_history_verdicts(stats, verdict):
    assert landcover.classify_history(stats, 2016)[0] == verdict


def test_woody_cover_decides_census_eligibility():
    stats = lambda items: {"p1": {"plot_ha": 1, "tree_ha": 0.02, "shrub_ha": 0.03},  # noqa: E731
                           "p2": {"plot_ha": 1, "tree_ha": 0.3, "shrub_ha": 0.0}, "_datasets": []}
    out = landcover.woody_eligibility([("p1", {}), ("p2", {})], stats=stats)
    assert out["p1"]["verdict"] == "census_eligible" and out["p2"]["verdict"] == "area_based_only"


def test_stocking_index_reports_trends_and_required_time_points():
    series = {str(y): 0.30 + (0.0 if y <= 2024 else 0.03 * (y - 2024)) for y in range(2014, 2028)}
    out = stocking.assess(series, 2024)
    assert out["verdict"] == "si_series_ready"
    assert abs(out["result"]["pre_project_slope"]["slope"]) < 1e-9
    assert out["result"]["post_start_slope"]["slope"] == pytest.approx(0.03)
    short = stocking.assess({"2023": 0.3, "2024": 0.31, "2025": 0.33}, 2024)
    assert short["verdict"] == "si_series_partial"


# ------------------------------------------------------------------ calculators
def test_vm0051_qa3_matches_a_hand_calculation():
    straw = [{"type": "straw_gt_30d", "rate_t_ha": 5}]
    unit = {"name": "stratum A", "area_ha": 100,
            "baseline": {"water_regime": "continuous", "preseason": "not_flooded_lt_180d", "cultivation_days": 120, "amendments": straw},
            "project": {"water_regime": "multiple_drainage", "preseason": "not_flooded_lt_180d", "cultivation_days": 120, "amendments": straw}}
    out = calc.vm0051_qa3([unit], efc=0.85, efc_source="IPCC 2019 Table 5.11, South Asia", gwp_ch4=28)
    sfo = (1 + 5 * 0.19) ** 0.59
    e_bsl = 0.85 * 1.0 * 1.0 * sfo * 120 * 1e-3 * 28
    e_wp = 0.85 * 0.55 * 1.0 * sfo * 120 * 1e-3 * 28
    assert out["units"][0]["baseline"]["emissions_t_co2e_ha"] == pytest.approx(e_bsl, abs=1e-3)
    assert out["gross_reduction_t_co2e"] == pytest.approx((e_bsl - e_wp) * 100, abs=0.05)
    assert out["small_project"] and out["uncertainty_deduction"] == 0.15
    assert out["net_reduction_t_co2e"] == pytest.approx(out["gross_reduction_t_co2e"] * 0.85, abs=0.01)
    assert "Not a credit figure" in out["disclaimer"]
    with pytest.raises(ValueError):
        calc.vm0051_qa3([{**unit, "project": {**unit["project"], "water_regime": "awd-ish"}}], 0.85, "x", 28)


def test_performance_benchmark_follows_appendix_1():
    assert sum(calc.idw_weights([1.0, 2.0, 4.0])) == pytest.approx(1.0)
    t = list(range(0, 8))
    flat = calc.wls_slope(t, [0.30 + (0.002 if i % 2 else -0.002) for i in t])
    rising = calc.wls_slope(t, [0.30 + 0.04 * i + (0.003 if i % 2 else -0.003) for i in t])
    pb = calc.performance_benchmark(flat, rising)
    assert pb["significant"] and pb["pb"] == 0.0 and pb["credit_share"] == 1.0   # control not gaining
    same = calc.performance_benchmark(rising, rising)
    assert not same["significant"] and same["pb"] == 1.0 and same["credit_share"] == 0.0
    ctrl = calc.wls_slope(t, [0.30 + 0.01 * i + (0.001 if i % 2 else -0.001) for i in t])
    partial = calc.performance_benchmark(ctrl, rising)
    assert partial["pb"] == pytest.approx(0.01 / 0.04, abs=0.02)
    assert calc.removals_with_pb(1000, 0.25, 0.1, leakage=50) == pytest.approx(1000 * 0.75 * 0.9 - 50)


# ------------------------------------------------------------------ runs for carbon projects
def _fake_providers():
    s1 = lambda items, start, end: {pid: _rice_series(start, step=12, years=3) for pid, _ in items}  # noqa: E731
    hist = lambda items, since: {**{pid: {"plot_ha": 0.64, "forest2020_ha": 0, "treecover2000_ha": 0, "loss_since_ha": 0}  # noqa: E731
                                       for pid, _ in items}, "_datasets": [{"id": "fake"}]}
    woody = lambda items: {**{pid: {"plot_ha": 0.64, "tree_ha": 0.01, "shrub_ha": 0} for pid, _ in items}, "_datasets": []}  # noqa: E731
    ndvi = lambda items, years, months: {**{pid: {str(y): 0.3 + 0.01 * max(0, y - 2024) for y in years} for pid, _ in items},  # noqa: E731
                                         "_datasets": []}
    bench = lambda geoms, start, years, r, n, m, seed: _bench_sample(start, years)  # noqa: E731
    optical = lambda items, b, e: {pid: _burn_series(b, burn_on=[date(2024, 11, 20)]) for pid, _ in items}  # noqa: E731
    fires = lambda items, b, e: {pid: ["2024-11-21"] for pid, _ in items}  # noqa: E731
    return service.Providers(history_stats=hist, woody_stats=woody, s1_series=s1, annual_index=ndvi,
                             benchmark_sampler=bench, optical_series=optical, fire_dates=fires)


def test_vm0051_and_vm0047_projects_run_their_checks():
    store = memory_storage()
    a = store.parcels.put(_parcel("paddy-1", 80.10, declared_crop="Rice"))
    b = store.parcels.put(_parcel("bund-trees", 80.11, declared_crop="Teak"))
    rice_p = store.esg_projects.put(EsgProject(name="AWD Guntur", frameworks=["vm0051"], parcel_ids=[a.parcel_id],
                                               period_start=date(2026, 6, 1)))
    tree_p = store.esg_projects.put(EsgProject(name="Bund trees", frameworks=["vm0047"], parcel_ids=[b.parcel_id],
                                               period_start=date(2024, 7, 1)))
    prov = _fake_providers()
    items = service.run_checks(store, rice_p, "vm0051", [a], providers=prov)
    assert {e.check for e in items} == {"geolocation", "land_history", "rice_water_regime", "residue_burning"}
    rw = next(e for e in items if e.check == "rice_water_regime")
    assert rw.verdict == "rice_detected" and rw.status == "requires_field"
    assert rw.provenance["datasets"][0]["id"] == "COPERNICUS/S1_GRD"
    m = {r["id"]: r for r in service.requirement_matrix(store, rice_p, "vm0051")}
    assert m["VM51-CLEAR"]["state"] == "evidence_ready" and m["VM51-ACT"]["state"] == "review"
    burn = next(e for e in items if e.check == "residue_burning")
    assert burn.result["baseline_events"] == 1 and burn.result["project_events"] == 0
    assert burn.verdict == "possible_burning" and m["VM51-BURN"]["parcels_covered"] == 1

    items = service.run_checks(store, tree_p, "vm0047", [b], providers=prov)
    by = {e.check: e for e in items}
    assert by["woody_eligibility"].verdict == "census_eligible"
    assert by["stocking_index"].result["start_year"] == 2024
    assert by["land_history"].result["since_year"] == 2014
    pb = by["performance_benchmark"]
    assert pb.parcel_id is None and pb.verdict == "benchmark_computed" and pb.result["credit_share"] > 0.5
    m = {r["id"]: r for r in service.requirement_matrix(store, tree_p, "vm0047")}
    assert m["VM47-PB"]["parcels_covered"] == 1 and m["VM47-PB"]["state"] == "evidence_ready"


def test_calculator_endpoints():
    app = FastAPI()
    app.include_router(esg_api.router)
    unit = {"area_ha": 10, "baseline": {"water_regime": "continuous", "preseason": "not_flooded_gt_180d", "cultivation_days": 110},
            "project": {"water_regime": "single_drainage", "preseason": "not_flooded_gt_180d", "cultivation_days": 110}}
    st, out = _asgi(app, "POST", "/v1/esg/calc/vm0051", {"units": [unit], "efc": 0.85, "efc_source": "IPCC SA", "gwp_ch4": 28})
    assert st == 200 and out["gross_reduction_t_co2e"] > 0 and out["units"][0]["project"]["sf_water"] == 0.71
    st, _ = _asgi(app, "POST", "/v1/esg/calc/vm0051", {"units": [unit], "efc": 0.85, "efc_source": "x", "gwp_ch4": 280})
    assert st == 422
    t = [0, 1, 2, 3, 4, 5]
    st, pb = _asgi(app, "POST", "/v1/esg/calc/vm0047-benchmark",
                   {"control": {"t": t, "y": [0.3, 0.301, 0.299, 0.3, 0.302, 0.3]},
                    "project": {"t": t, "y": [0.3, 0.34, 0.38, 0.43, 0.46, 0.5]}})
    assert st == 200 and pb["significant"] and math.isclose(pb["credit_share"], 1.0)


# ------------------------------------------------------------------ VM0047 control plots and benchmark
def _bench_sample(start, years, project_slope=0.03, control_slope=0.0, n=30, m=200, seed=3, shift=0.0):
    """Synthetic donor pool: the same historic distribution for project and candidates,
    project plots gaining project_slope per year after the start, controls control_slope."""
    import random as _r

    rng = _r.Random(seed)

    def plot(pid, base, slope):
        return {"id": pid, "lon": 75.0, "lat": 19.0,
                "si": {str(y): round(base + (slope * (y - start) if y > start else 0.0) + rng.gauss(0, 0.004), 4)
                       for y in years}}
    proj = [plot(f"p{i}", 0.25 + 0.002 * (i % 10), project_slope) for i in range(n)]
    cand = [plot(f"c{i}", 0.25 + shift + 0.002 * (i % 10), control_slope) for i in range(m)]
    return {"project": proj, "candidates": cand, "_context": {"state": "Maharashtra", "biome": "test", "datasets": []}}


def test_benchmark_matches_on_history_and_credits_the_difference():
    years = list(range(2014, 2027))
    res = benchmark.evaluate(_bench_sample(2022, years), 2022)
    r = res["result"]
    assert res["verdict"] == "benchmark_computed" and r["match_valid"] and all(v <= 0.25 for v in r["sdm"])
    assert r["k"] == 3 and r["project_plots"] == 30 and len(r["matched_sets"][0]["controls"]) == 3
    assert r["significant"] and r["pb"] == 0.0 and r["credit_share"] == 1.0
    assert r["years_used"] == [2022, 2023, 2024, 2025, 2026]
    # no controls reused across project plots (matching without replacement)
    ids = [c["id"] for s in r["matched_sets"] for c in s["controls"]]
    assert len(ids) == len(set(ids))


def test_benchmark_gives_no_credit_when_controls_gain_the_same():
    years = list(range(2014, 2027))
    res = benchmark.evaluate(_bench_sample(2022, years, project_slope=0.03, control_slope=0.03), 2022)
    assert res["result"]["pb"] == 1.0 and res["result"]["credit_share"] == 0.0


def test_benchmark_refuses_a_bad_match_and_waits_for_years():
    years = list(range(2014, 2027))
    bad = benchmark.evaluate(_bench_sample(2022, years, shift=0.2), 2022)   # every candidate far greener in history
    assert bad["verdict"] == "match_not_valid" and [a["k"] for a in bad["result"]["attempts"]] == [3, 2, 1]
    early = benchmark.evaluate(_bench_sample(2026, list(range(2016, 2027))), 2026)
    assert early["verdict"] == "matched_awaiting_years"


# ------------------------------------------------------------------ residue burning
def _burn_series(begin, burn_on=(), step=5, days=3 * 365):
    """Synthetic Sentinel-2 field means: green crop, bare stubble after harvest, a char scar on burn days."""
    out, d = [], begin
    while d < begin + timedelta(days=days):
        doy = d.timetuple().tm_yday
        green = 200 <= doy <= 300                             # kharif canopy
        nbr, ndvi = (0.45, 0.7) if green else (0.25, 0.22)
        for b in burn_on:
            if 0 <= (d - b).days <= 10:
                nbr, ndvi = -0.05, 0.12                       # charred residue
        out.append((d.isoformat(), nbr, ndvi, 1.0))
        d += timedelta(days=step)
    return out


def test_burn_scar_with_a_fire_is_detected_and_split_by_period():
    from esg_carbon import burning

    series = _burn_series(date(2023, 6, 1), burn_on=[date(2024, 11, 20), date(2026, 11, 18)], days=4 * 365)
    res = burning.assess(series, ["2026-11-19", "2025-03-02"], start=date(2026, 6, 1))
    r = res["result"]
    assert res["verdict"] == "burning_detected" and res["status"] == "requires_field"
    assert r["baseline_events"] == 1 and r["project_events"] == 1
    assert [e["confirmed"] for e in r["events"]] == [False, True]
    assert r["fire_only"] == ["2025-03-02"]                    # a fire nearby without a scar on this field


def test_harvest_alone_is_not_a_burn_and_clouds_mean_not_assessed():
    from esg_carbon import burning

    clean = burning.assess(_burn_series(date(2023, 6, 1)), [], start=date(2026, 6, 1))
    assert clean["verdict"] == "no_burning_seen" and clean["result"]["events"] == []
    assert burning.assess(_burn_series(date(2023, 6, 1))[:5], [], start=date(2026, 6, 1))["verdict"] == "not_assessed"


def test_flooding_for_transplanting_is_not_a_burn():
    from esg_carbon import burning

    series = [(d, nbr, ndvi, cf, 0.35 if nbr < 0 else -0.3)          # the "scar" is standing water
              for d, nbr, ndvi, cf in _burn_series(date(2023, 6, 1), burn_on=[date(2024, 7, 10)])]
    res = burning.assess(series, [], start=date(2026, 6, 1))
    assert res["verdict"] == "no_burning_seen" and res["result"]["flooding_drops_ignored"] == 1


# ------------------------------------------------------------------ climate-risk exposure
def _climate(deficient_every=0, hot=5, heavy=0.5, water=1.0):
    years = range(1991, 2026)
    return {"monsoon": {str(y): (500 if deficient_every and y % deficient_every == 0 else 900) for y in years},
            "heavy_days": {str(y): heavy for y in years},
            "hot_days": {str(y): hot for y in range(2006, 2026)},
            "water_occurrence": water}


def test_climate_hazards_are_scored_with_reason_codes():
    from esg_carbon import climate

    calm = climate.assess(_climate())
    assert calm["result"]["level"] == "low" and calm["result"]["reason_codes"] == []
    harsh = climate.assess(_climate(deficient_every=3, hot=45, heavy=4, water=40))
    r = harsh["result"]
    assert harsh["verdict"] == "exposure_high" and harsh["risk"] == "high"
    assert r["hazards"]["drought"]["level"] == "high" and r["hazards"]["heat"]["score"] >= 70
    assert len(r["reason_codes"]) == 4 and r["hazards"]["heat"]["change"] == 0
    assert climate.score(15, 10, 30) == 47.5                      # documented interpolation
    assert climate.assess({})["verdict"] == "not_assessed"


def test_climate_project_rolls_up_the_portfolio_by_district():
    store = memory_storage()
    a = store.parcels.put(_parcel("loan-1", 75.00, lgd={"state": "Maharashtra", "district": "Beed"}, area_ha=2.0))
    b = store.parcels.put(_parcel("loan-2", 75.01, lgd={"state": "Maharashtra", "district": "Latur"}, area_ha=1.0))
    pr = store.esg_projects.put(EsgProject(name="Kharif loan book", frameworks=["climate_risk"],
                                           parcel_ids=[a.parcel_id, b.parcel_id]))
    stats = lambda items: {a.parcel_id: _climate(deficient_every=3, hot=45, heavy=4, water=40),  # noqa: E731
                           b.parcel_id: _climate(), "_datasets": [{"id": "fake"}]}
    items = service.run_checks(store, pr, "climate_risk", [a, b], providers=service.Providers(climate_stats=stats))
    port = next(e for e in items if e.check == "climate_portfolio")
    assert port.parcel_id is None and port.result["by_level"] == {"low": 1, "medium": 0, "high": 1}
    assert port.result["by_district"][0]["district"].startswith("Beed")
    assert port.result["share_area_high"] == pytest.approx(2 / 3, abs=1e-3)
    m = {r["id"]: r for r in service.requirement_matrix(store, pr, "climate_risk")}
    assert m["CR-PHYSICAL"]["state"] == "attention" and m["CR-PORTFOLIO"]["parcels_covered"] == 2
