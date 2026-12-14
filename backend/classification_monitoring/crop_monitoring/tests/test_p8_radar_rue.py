"""P8: radar sowing evidence per orbit track (S9) and the radiation-use yield line (S7)."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from src.raster import sowing as sw
from src.raster import yield_index as yi

BARE = (-22.0, -10.0)       # VH dB, cross-ratio dB: bare soil
CANOPY = (-16.0, -7.0)      # canopy


def _looks(start: date, step: int, n: int, emerge_after: int):
    dates = [start + timedelta(days=step * i) for i in range(n)]
    vh = np.array([BARE[0] if i < emerge_after else CANOPY[0] for i in range(n)])
    cr = np.array([BARE[1] if i < emerge_after else CANOPY[1] for i in range(n)])
    return dates, vh, cr


def test_cue_spread_grows_with_the_revisit_gap():
    assert sw.radar_cue_sigma(0) == pytest.approx(sw.RADAR_SIGMA)
    assert sw.radar_cue_sigma(6) < sw.radar_cue_sigma(12) < sw.radar_cue_sigma(24)
    # 24-day gap: sqrt(81 + 48)
    assert sw.radar_cue_sigma(24) == pytest.approx(np.sqrt(sw.RADAR_SIGMA ** 2 + 48.0))


def test_detail_reports_gap_and_looks_per_track():
    d1, vh1, cr1 = _looks(date(2026, 6, 2), 12, 8, 3)        # track A
    d2, vh2, cr2 = _looks(date(2026, 6, 8), 12, 8, 3)        # track B, offset 6 days
    dates = d1 + d2
    vh, cr = np.concatenate([vh1, vh2]), np.concatenate([cr1, cr2])
    tracks = ["DESCENDING 63"] * 8 + ["ASCENDING 27"] * 8
    ev = sw.radar_emergence_detail(dates, vh, cr, None, tracks)
    assert ev["looks"] == 16
    assert ev["median_revisit_days"] == 6.0
    # merged emergence equals the old function's answer (behaviour unchanged)
    assert ev["date"] == sw.radar_emergence(dates, vh, cr)
    assert ev["gap_days"] == 6
    by = {t["track"]: t for t in ev["tracks"]}
    assert by["DESCENDING 63"]["looks"] == 8 and by["DESCENDING 63"]["emergence"] == d1[3]
    assert by["ASCENDING 27"]["emergence"] == d2[3]


def test_detail_without_emergence_still_counts_looks():
    dates, vh, cr = _looks(date(2026, 6, 1), 12, 5, 99)       # bare all season
    ev = sw.radar_emergence_detail(dates, vh, cr)
    assert ev["date"] is None and ev["gap_days"] is None and ev["looks"] == 5


def _season(ndvi_peak=0.7, n=200):
    days = [date(2026, 6, 15) + timedelta(days=i) for i in range(n)]
    das = np.arange(n)
    ndvi = 0.18 + (ndvi_peak - 0.18) * (1 / (1 + np.exp(-0.1 * (das - 45))) - 1 / (1 + np.exp(-0.08 * (das - 150))))
    return days, ndvi


def test_fapar_is_zero_on_bare_soil_and_capped():
    assert yi.fapar_from_ndvi(0.14) == 0.0 and yi.fapar_from_ndvi(0.15) < 0.01
    assert yi.fapar_from_ndvi(0.95) == pytest.approx(yi.FAPAR_MAX)


def test_rue_line_scales_with_rue_harvest_index_and_water():
    days, ndvi = _season()
    par = {d: 9.0 for d in days}
    base = yi.rue_estimate(days, ndvi, days[0], days[-1], par, None, 190, 1.6, 0.12, "lint")
    assert base["basis"] == "radiation_use" and base["product"] == "lint"
    assert base["observed_season_share"] == 1.0
    double = yi.rue_estimate(days, ndvi, days[0], days[-1], par, None, 190, 3.2, 0.12, "lint")
    assert double["yield_t_ha"] == pytest.approx(2 * base["yield_t_ha"], rel=1e-3)
    dry = yi.rue_estimate(days, ndvi, days[0], days[-1], par, None, 190, 1.6, 0.12, "lint",
                          water_by_day={d: 0.5 for d in days})
    assert dry["yield_t_ha"] == pytest.approx(0.5 * base["yield_t_ha"], rel=1e-3)
    assert dry["water_scalar_mean"] == 0.5


def test_in_season_rue_is_a_forecast_with_a_wider_band():
    days, ndvi = _season()
    par = {d: 9.0 for d in days[:80]}               # weather only up to as_of
    ref = lambda das: float(0.18 + 0.5 * (1 / (1 + np.exp(-0.1 * (das - 45)))))  # noqa: E731
    mid = yi.rue_estimate(days, ndvi, days[0], days[79], par, ref, 190, 1.6, 0.12)
    end = yi.rue_estimate(days, ndvi, days[0], days[-1], {d: 9.0 for d in days}, ref, 190, 1.6, 0.12)
    assert mid["observed_season_share"] < 0.5
    width = lambda r: (r["yield_p90"] - r["yield_p10"]) / r["yield_t_ha"]  # noqa: E731
    assert width(mid) > width(end)


def test_rue_line_stops_at_observed_harvest_and_needs_pack_values():
    days, ndvi = _season()
    par = {d: 9.0 for d in days}
    full = yi.rue_estimate(days, ndvi, days[0], days[-1], par, None, 190, 1.6, 0.12)
    cut = yi.rue_estimate(days, ndvi, days[0], days[-1], par, None, 190, 1.6, 0.12, harvest_day=days[100])
    assert cut["yield_t_ha"] < full["yield_t_ha"] and cut["season_end"] == days[100].isoformat()
    assert yi.rue_estimate(days, ndvi, days[0], days[-1], par, None, 190, None, 0.12)["basis"] == "not_available"


def test_combined_shows_disagreement_instead_of_hiding_it():
    a = {"basis": "district_anchored", "yield_t_ha": 0.5, "yield_p10": 0.4, "yield_p90": 0.6}
    b = {"basis": "radiation_use", "yield_t_ha": 0.9, "yield_p10": 0.6, "yield_p90": 1.2}
    # An uncalibrated (attainable) line is never averaged into the published value.
    assert yi.combine(a, {**b, "kind": "attainable"}) is None
    c = yi.combine(a, b)
    assert c["yield_t_ha"] == pytest.approx(0.7)
    assert c["yield_p10"] == pytest.approx(0.2) and c["yield_p90"] == pytest.approx(1.4)
    assert c["disagreement_pct"] == pytest.approx(57.1, abs=0.1)
    assert yi.combine({"yield_t_ha": None}, b) is None


def test_cotton_and_groundnut_packs_carry_radiation_use_values():
    from src.raster import knowledge as kn

    kb = kn.EngineKnowledge(season="kharif", location={"state": "Gujarat", "district": "Amreli"})
    cot, gn = kb.radiation_use("Cotton"), kb.radiation_use("Groundnut")
    assert cot["product"] == "lint" and 1.18 <= cot["rue"] <= 1.71
    assert gn["product"] == "pods" and 1.28 <= gn["rue"] <= 2.02


# ── S5 kharif heat rules (cotton, groundnut) ──────────────────────────────────
def _heat(crop, tmax_days, stage, state=None):
    from types import SimpleNamespace

    from fi_core import risk
    from fi_core.knowledge import resolve

    start = date(2026, 9, 1)
    base = dict(tmax=33.0, tmin=24.0, tmean=28.0, vpd=1.5, rain_p50=0.0)
    days = [SimpleNamespace(date=start + timedelta(days=i), **{**base, **({"tmax": t} if t else {})})
            for i, t in enumerate(tmax_days)]
    rp = resolve(crop, season="kharif", **({"state": state} if state else {}))
    rules = [r for r in risk.rules_for(rp.risk_rules) if r["kind"] == "heat_stress_window"]
    return risk.evaluate(rules, days, lambda d: (stage, (d - start).days + 70), start + timedelta(days=30))


def test_cotton_heat_fires_at_flowering_and_not_on_ordinary_monsoon_days():
    ordinary = [35.0] * 10                                    # hot but normal monsoon days
    assert not _heat("Cotton", ordinary, "flowering")
    hot = [None] * 3 + [37.0] * 3 + [None] * 3 + [41.0] + [None] * 3
    ids = {w["rule_id"] for w in _heat("Cotton", hot, "flowering", state="Gujarat")}
    assert ids == {"CTN-HEAT", "CTN-HEAT-SEVERE"}
    assert not _heat("Cotton", hot, "vegetative")             # not a sensitive stage


def test_groundnut_heat_at_flowering():
    wins = _heat("Groundnut", [None] * 2 + [36.0] * 2 + [None] * 2, "flowering", state="Gujarat")
    assert [w["rule_id"] for w in wins] == ["GNT-HEAT"]
    assert wins[0]["status"] == "draft" and wins[0]["source"] == "PRASAD-1999-GROUNDNUT-HEAT"
    assert not _heat("Groundnut", [36.0] * 4, "vegetative")


def test_check_script_measures_radar_lag_and_satellite_error(tmp_path):
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import sowing_yield_check as chk

    rec = {"field_id": "f1", "crop": "Cotton", "sowing": {"status": "provided", "date": "2026-06-20"},
           "sowing_model": {"used": True, "shift_days": 3},
           "sowing_evidence": {"radar": {"looks": 20, "median_revisit_days": 6.0, "emergence": "2026-07-25",
                                         "gap_days": 6, "lag_days": 32, "tracks": []},
                               "satellite_only": {"status": "estimated", "date": "2026-06-24",
                                                  "p10": "2026-06-15", "p90": "2026-07-01"}, "cues": []},
           "yield": {"radiation_use": {"yield_t_ha": 0.6, "product": "lint"}}}
    (tmp_path / "v_kharif_2026-11-01.json").write_text(json.dumps({"season": "kharif", "as_of": "2026-11-01",
                                                                     "records": [rec]}), encoding="utf-8")
    rows = chk.rows_from_docs(list(tmp_path.glob("*.json")))
    assert rows[0]["radar_lag_observed"] == 35 and rows[0]["sat_error_days"] == 4 and rows[0]["sat_covered"]
    s = chk.summarise(rows, {"Cotton": 0.45})["Cotton"]
    assert s["radar_lag_error_days_all"]["median"] == 3 and s["satellite_only_p10_p90_coverage"] == 1.0
    assert s["rue_t_ha"]["median"] == 0.6 and s["national_order_of_magnitude_t_ha"] == 0.45


def test_radar_cue_is_dated_at_the_middle_of_the_gap():
    dates, vh, cr = _looks(date(2026, 6, 2), 12, 8, 3)
    ev = sw.radar_emergence_detail(dates, vh, cr)
    assert ev["date"] == dates[3] and ev["gap_days"] == 12
    assert ev["crossing"] == dates[3] - timedelta(days=6)
