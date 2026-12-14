"""Pest / disease risk windows: rule data, merging and evaluation."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from fi_core import risk
from fi_core.knowledge import Library, Pack, default_library
from fi_core.knowledge.schema import OnsetRule, RiskRule

RULE = {"id": "T-HUMID", "source": "GEN-PEST-WEATHER", "status": "template", "kind": "disease_risk_window",
        "agent": "test blight", "stages": ["flowering"], "day": {"rh_min": 85, "tmean_min": 18, "tmean_max": 30},
        "min_run_days": 3, "high_run_days": 5, "expires_days": 4}


def _weather(start: date, rh_by_day: list[float], tmean: float = 25.0):
    out = []
    for i, rh in enumerate(rh_by_day):
        es = risk.saturation_vp_kpa(tmean)
        out.append({"date": start + timedelta(days=i), "tmean": tmean, "tmax": tmean + 5, "tmin": tmean - 5,
                    "vpd": es * (1 - rh / 100.0), "rain_p50": 0.0})
    return out


def test_rh_from_vpd_round_trips_and_clips():
    es = risk.saturation_vp_kpa(25.0)
    assert risk.rh_from_vpd(25.0, es * 0.2) == pytest.approx(80.0)
    assert risk.rh_from_vpd(25.0, 0.0) == 100.0 and risk.rh_from_vpd(25.0, 99.0) == 0.0
    assert risk.rh_from_vpd(25.0, float("nan")) is None


def test_missing_weather_never_confirms_a_risk():
    assert not risk.day_matches({"rh_min": 80}, risk.Day(date(2026, 8, 1), 30, 20, 25, None, 0))
    assert risk.day_matches({}, risk.Day(date(2026, 8, 1), 30, 20, 25, None, 0))


def test_window_needs_the_run_the_stage_and_says_how_bad():
    start = date(2026, 8, 1)
    rh = [70, 90, 90, 70, 90, 90, 90, 90, 90, 90, 60, 60]       # 2-day run (too short), then a 6-day run
    rule = RiskRule.model_validate(RULE).model_dump(mode="json")
    wins = risk.evaluate([rule], _weather(start, rh), lambda d: ("flowering", 60), start + timedelta(days=11))
    assert len(wins) == 1
    w = wins[0]
    assert (w["start"], w["end"], w["days"], w["severity"]) == ("2026-08-05", "2026-08-10", 6, "high")
    assert w["active"] and w["expires"] == "2026-08-14"
    assert "not a detection" in w["note"] and w["evidence"]["mean_rh_pct"] == pytest.approx(90.0)
    # Same weather, wrong stage: nothing.
    assert risk.evaluate([rule], _weather(start, rh), lambda d: ("vegetative", 20), start + timedelta(days=11)) == []
    # Long after the run, the window has expired.
    late = risk.evaluate([rule], _weather(start, rh), lambda d: ("flowering", 60), start + timedelta(days=30))
    assert not late[0]["active"]


def test_das_scope_and_gaps_in_weather_split_runs():
    rule = {**RiskRule.model_validate({**RULE, "stages": None, "das": [50, 70]}).model_dump(mode="json")}
    start = date(2026, 8, 1)
    wx = _weather(start, [90] * 6)
    del wx[3]                                                   # a missing day breaks the run
    sow = start - timedelta(days=55)
    wins = risk.evaluate([rule], wx, lambda d: (None, (d - sow).days), start + timedelta(days=6))
    assert [w["days"] for w in wins] == [3]                     # 3 days before the gap; 2 after are too few


def test_generic_rules_cover_only_missing_kinds():
    crop_rules = [{**RULE, "kind": "pest_risk_window", "id": "T-PEST"}]
    ids = [r["id"] for r in risk.rules_for(crop_rules)]
    assert "T-PEST" in ids and "GEN-FOLIAR-DISEASE" in ids and "GEN-SUCKING-PEST" not in ids
    assert {r["id"] for r in risk.rules_for([])} == {"GEN-FOLIAR-DISEASE", "GEN-SUCKING-PEST"}


def test_schema_rejects_unscoped_rules_and_onset_without_criterion():
    with pytest.raises(ValidationError):
        RiskRule.model_validate({**RULE, "stages": None})
    with pytest.raises(ValidationError):
        RiskRule.model_validate({**RULE, "high_run_days": 2})
    with pytest.raises(ValidationError):
        OnsetRule.model_validate({"search_from": [6, 1], "search_to": [8, 31], "threshold_mm": 0,
                                  "dry_spell_days": 8, "dry_day_mm": 1, "rainfed_lag_max_days": 21})
    ok = OnsetRule.model_validate({"search_from": [6, 1], "search_to": [8, 31], "threshold_mm": 0,
                                   "dry_spell_days": 8, "dry_day_mm": 1, "rainfed_lag_max_days": 21,
                                   "spell_mm": 20, "spell_days": 3, "prior_floor": 0.15})
    assert ok.prior_floor == 0.15


def test_local_pack_retunes_one_rule_and_keeps_the_rest():
    base = default_library()
    local = Pack.model_validate({       # Cumin has national rules and no zone pack yet
        "crop": "Cumin", "level": "zone", "scope_id": "GJ-north-saurashtra",
        "common": {"risk_rules": [{**RULE, "id": "CMN-BLIGHT", "stages": ["reproductive"], "min_run_days": 1}]},
    })
    lib = Library(base.packs + [local], base.zones, base.aliases)
    rules = {r["id"]: r for r in lib.resolve("Cumin", zone_id="GJ-north-saurashtra", season="rabi").risk_rules}
    assert set(rules) == {"CMN-BLIGHT", "CMN-APHID", "CMN-FROST"}          # CMN-FROST added in P3 (S5)
    assert rules["CMN-BLIGHT"]["scope"] == "zone:GJ-north-saurashtra" and rules["CMN-BLIGHT"]["min_run_days"] == 1
    assert rules["CMN-APHID"]["scope"] == "national:national"
    elsewhere = {r["id"]: r for r in lib.resolve("Cumin", state="Rajasthan", season="rabi").risk_rules}
    assert elsewhere["CMN-BLIGHT"]["scope"] == "national:national"


def test_shipped_crop_rules_load_with_sources():
    lib = default_library()
    for crop, season in (("Cotton", "kharif"), ("Groundnut", "kharif"), ("Wheat", "rabi"),
                         ("Gram", "rabi"), ("Cumin", "rabi"), ("Castor", "kharif")):
        rules = lib.resolve(crop, season=season).risk_rules
        assert rules, crop
        for r in rules:
            # Not yet reviewed: generic templates, or sourced drafts (P3 heat / cold rules, Gujarat
            # cumin blight). A draft must cite a real source, not only a generic template.
            assert r["status"] in ("template", "draft") and r["source"], (crop, r["id"])
            if r["status"] == "draft":
                assert any(not s.startswith(("GEN-", "TEMPLATE-")) for s in r["source"].split("+")), r["id"]
    pbw = {r["id"]: r for r in lib.resolve("Cotton", season="kharif").risk_rules}["CTN-PINK-BOLLWORM"]
    assert "high_run_days" not in pbw                           # stage window, never "high"
