"""P3 rabi readiness (docs/deep-research-report-reviewed.md sections 6.2 and 11.4).

* S5: stage-aware heat / cold windows for wheat, gram and cumin (cited, draft or template),
  and the Gujarat retune of cumin blight.
* S6: a thermal (GDD) stage clock a pack can switch on; no crop uses it yet.
* S4: a rabi village normal aligned on the sowing-window start; kharif unchanged.
"""
from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("fi_core.knowledge")

from fi_core import risk  # noqa: E402
from fi_core.knowledge import resolve  # noqa: E402
from src.raster import engine  # noqa: E402
from src.raster import knowledge as kn  # noqa: E402
from src.raster import village_normal as vn  # noqa: E402

START = date(2027, 1, 1)


def _days(spec):
    """spec: list of dicts, one per day (keys override the base day)."""
    base = dict(tmax=28.0, tmin=12.0, tmean=20.0, vpd=1.2, rain_p50=0.0)
    return [SimpleNamespace(date=START + timedelta(days=i), **{**base, **d}) for i, d in enumerate(spec)]


def _windows(crop, weather, stage, state=None, kind=None):
    rp = resolve(crop, season="rabi", **({"state": state} if state else {}))
    rules = [r for r in risk.rules_for(rp.risk_rules) if kind is None or r["kind"] == kind]
    return risk.evaluate(rules, weather, lambda d: (stage, (d - START).days + 60), START + timedelta(days=60))


# ── S5 rules ───────────────────────────────────────────────────────────────
def test_wheat_terminal_heat_at_grain_fill_only():
    hot = _days([{}] * 5 + [{"tmax": 33.0}] * 3 + [{"tmax": 36.0}] * 2 + [{}] * 5)
    wins = _windows("Wheat", hot, "grain fill", kind="heat_stress_window")
    ids = {w["rule_id"] for w in wins}
    assert ids == {"WHT-HEAT", "WHT-HEAT-SEVERE"}
    severe = next(w for w in wins if w["rule_id"] == "WHT-HEAT-SEVERE")
    assert severe["severity"] == "high" and severe["status"] == "draft" and severe["source"] == "FPLS-2023-WHEAT-HEAT"
    assert not _windows("Wheat", hot, "tillering", kind="heat_stress_window")       # not a sensitive stage


def test_gram_cold_and_heat_at_flowering():
    cold = _days([{"tmean": 13.0, "tmax": 22.0, "tmin": 5.0}] * 4)
    assert [w["rule_id"] for w in _windows("Gram", cold, "flowering", kind="cold_stress_window")] == ["GRM-COLD"]
    hot = _days([{"tmax": 36.0}] * 3)
    assert [w["rule_id"] for w in _windows("Gram", hot, "pod fill", kind="heat_stress_window")] == ["GRM-HEAT"]
    assert not _windows("Gram", cold, "vegetative", kind="cold_stress_window")


def test_cumin_frost_is_a_template_window():
    frost = _days([{}] * 3 + [{"tmin": 2.0}] + [{}] * 3)
    wins = _windows("Cumin", frost, "reproductive", kind="cold_stress_window")
    assert [w["rule_id"] for w in wins] == ["CMN-FROST"] and wins[0]["status"] == "template"


def test_gujarat_retunes_cumin_blight():
    rp_gj = resolve("Cumin", season="rabi", state="Gujarat")
    rp_rj = resolve("Cumin", season="rabi", state="Rajasthan")
    gj = next(r for r in rp_gj.risk_rules if r["id"] == "CMN-BLIGHT")
    rj = next(r for r in rp_rj.risk_rules if r["id"] == "CMN-BLIGHT")
    assert gj["scope"] == "state:Gujarat" and gj["status"] == "draft" and gj["day"]["tmax_min"] == 29
    assert rj["scope"] == "national:national" and rj["status"] == "template"


def test_heat_and_cold_windows_become_alerts():
    from farm_monitoring.state_updater import alerts_from_risk

    wins = [{"kind": k, "start": "2027-02-01", "expires": "2027-02-05", "end": "2027-02-02", "days": 2,
             "severity": "moderate", "rule_id": "X", "agent": "a", "stage": "grain fill"}
            for k in ("heat_stress_window", "cold_stress_window", "pest_risk_window", "something_else")]
    kinds = [a.type for a in alerts_from_risk("pcl_x", wins)]
    assert kinds == ["heat_stress_window", "cold_stress_window", "pest_risk_window"]


# ── S6 thermal clock ───────────────────────────────────────────────────────
def test_gdd_since_and_missing_days():
    t = {START + timedelta(days=i): 15.0 for i in range(10)}
    assert engine.gdd_since(t, 5.0, START, START + timedelta(days=9)) == 100.0
    del t[START + timedelta(days=3)], t[START + timedelta(days=4)]
    assert engine.gdd_since(t, 5.0, START, START + timedelta(days=9)) is None      # 20 % missing


def test_no_crop_is_on_the_gdd_clock_yet():
    kb = kn.EngineKnowledge("rabi", location={"state": "Gujarat"})
    for crop in ("Wheat", "Gram", "Cumin", "Cotton", "Groundnut"):
        assert kb.stage_clock(crop) == "das", crop
    assert kb.base_temp("Wheat") == 0.0 and kb.base_temp("Gram") == 5.0


def test_gdd_clock_when_a_pack_switches_it_on(monkeypatch):
    kb = kn.EngineKnowledge("rabi", location={"state": "Gujarat"})
    monkeypatch.setattr(kb, "stage_clock", lambda crop: "gdd")
    monkeypatch.setattr(kb, "gdd_bands", lambda crop: ((0, 300, "establishment"), (300, 900, "tillering"),
                                                        (900, 1300, "heading"), (1300, 1800, "grain fill"),
                                                        (1800, 9e9, "maturity")))
    temps = {START + timedelta(days=i): 20.0 for i in range(120)}           # base 0 C -> 20 GDD a day
    curve = kb.curves(["Wheat"]).get("Wheat")
    stage = lambda day, t=temps: engine._crop_stage(kb, "Wheat", START, day, 1.0, curve, False, t)  # noqa: E731
    assert stage(START + timedelta(days=10)) == "establishment"              # 220 GDD
    assert stage(START + timedelta(days=50)) == "heading"                    # 1020 GDD
    assert stage(START + timedelta(days=70)) == "grain fill"                 # 1420 GDD
    no_temps = engine._crop_stage(kb, "Wheat", START, START + timedelta(days=50), 1.0, curve, False, {})
    assert no_temps == engine._crop_stage(kb, "Wheat", START, START + timedelta(days=50), 1.0, curve, False)


def test_updater_records_gdd_since_sowing():
    from farm_monitoring.state_updater import phenology_clock

    doc = {"knowledge": {"crops": {"Wheat": {"base_temp_c": 0.0, "stage_clock": "das"}}},
           "weather": {"days": [{"date": (START + timedelta(days=i)).isoformat(), "tmax": 26.0, "tmin": 10.0}
                                for i in range(31)]}}
    out = phenology_clock("Wheat", START, START + timedelta(days=30), doc)
    assert out == {"clock": "das", "base_temp_c": 0.0, "gdd_since_sowing": 31 * 18, "sowing": START.isoformat()}
    assert phenology_clock("Unknown", START, START + timedelta(days=30), doc)["gdd_since_sowing"] is None


# ── S4 rabi village normal ─────────────────────────────────────────────────
def test_past_years_follow_the_run_year():
    assert list(vn.past_years(2026)) == list(range(2019, 2026))              # unchanged for kharif 2026
    assert list(vn.past_years(2027)) == list(range(2020, 2027))
    assert vn.rabi_anchor(2026, 10) == date(2026, 10, 1) and vn.rabi_anchor(2026, 1) == date(2027, 1, 1)


def _fake_series(peak_day_of_season: int, level: float):
    def series(ee, region, year, season="kharif"):
        first = date(year, *vn.RABI_START) if season == "rabi" else date(year, 5, 1)
        out = {}
        for k in range(vn.RABI_BINS if season == "rabi" else 21):
            d = first + timedelta(days=10 * k)
            x = (d - first).days
            out[d] = 0.2 + level * np.exp(-((x - peak_day_of_season) / 40.0) ** 2)
        return out, {}
    return series


def test_rabi_normal_aligns_on_the_sowing_window(monkeypatch):
    import src.raster.fetch as fetch

    class EE:
        class Geometry:
            @staticmethod
            def Rectangle(b):
                return b
    monkeypatch.setattr(fetch, "_ee", lambda: EE)
    monkeypatch.setattr(vn, "_year_series", _fake_series(110, 0.5))
    grid = SimpleNamespace(lonlat_bounds=lambda: (70.7, 22.2, 70.8, 22.3))
    anchor = vn.rabi_anchor(2026, 10)
    first = date(2026, *vn.RABI_START)
    healthy = {first + timedelta(days=10 * k): 0.2 + 0.5 * np.exp(-((10 * k - 110) / 40.0) ** 2) for k in range(15)}
    poor = {d: v * 0.6 for d, v in healthy.items()}
    ok = vn.compute(grid, healthy, anchor, season="rabi", rabi_sow_month=10, run_year=2026)
    bad = vn.compute(grid, poor, anchor, season="rabi", rabi_sow_month=10, run_year=2026)
    assert ok["alignment"] == "sowing_window" and ok["anchor"] == "2026-10-01"
    assert ok["offsets_days"] == vn.RABI_OFFSETS and ok["years"] == list(range(2019, 2026))
    assert ok["onsets"][2019] == "2019-10-01"
    assert ok["status"] == "near_normal" and bad["status"] == "below_normal"
