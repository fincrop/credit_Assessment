"""Any location, no region configuration (owner direction, 26 Nov 2026).

A village whose district has no pack of its own must still get sensible,
non-drastic output from national crop knowledge plus generic, data-driven
rules -- and never Marathwada's values. Legacy callers (no location) keep
Marathwada parity (test_engine_knowledge).
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

pytest.importorskip("fi_core.knowledge")

from src.raster import knowledge as kn  # noqa: E402
from src.raster import reference as rf  # noqa: E402
from src.raster import sowing as sw  # noqa: E402
from test_engine_knowledge import _run, built  # noqa: E402,F401  (fixture reuse)

UNMAPPED = {"state": "Karnataka", "district": "Bidar"}


# ---------------------------------------------------------------- location lookup
def test_unmapped_location_uses_national_knowledge_not_marathwada():
    kb = kn.EngineKnowledge("kharif", location=UNMAPPED)
    assert not kb.legacy and kb.zone_id is None
    rp = kb.pack("Cotton")
    assert rp.scopes_used == ("Cotton@national:national",)
    assert rp.block("curves")["ndvi"]["curve_source"] == "parametric_default"   # not labelled_mh2023
    rule, anchored, source = kb.onset({"Cotton"})
    assert anchored and source == "generic:agronomic_onset" and rule.prior_floor > 0


def test_mapped_location_and_national_sentinel():
    assert kn.EngineKnowledge("kharif", location={"state": "Gujarat", "district": "Rajkot"}).zone_id == \
        "GJ-north-saurashtra"
    nat = kn.EngineKnowledge("kharif", kn.NATIONAL)
    assert not nat.legacy and nat.zone_id is None
    assert nat.pack("Cotton").scopes_used == ("Cotton@national:national",)
    assert kn.EngineKnowledge("kharif").legacy                   # no location at all: legacy parity


def test_state_pack_applies_without_a_zone_mapping():
    # Cumin has a Gujarat state pack; a Gujarat district missing from the zone map still uses it.
    kb = kn.EngineKnowledge("rabi", location={"state": "Gujarat", "district": "Not-a-mapped-district"})
    assert "Cumin@state:Gujarat" in kb.pack("Cumin").scopes_used


# ---------------------------------------------------------------- curves for crops without one
def test_crops_without_a_curve_get_one_from_season_length():
    kb = kn.EngineKnowledge("rabi", location=UNMAPPED)
    curves = kb.curves({"Cumin", "Wheat", "Gram"})
    for crop, days in (("Cumin", 122), ("Wheat", 130), ("Gram", 120)):
        c = curves[crop]
        assert c.source == kn.DERIVED_CURVE_SOURCE
        assert abs(c.season_days - days) < 1                      # shape scaled to the pack's length
        assert 0.4 < c.peak_das / days < 0.55                      # peak mid-season, like every real curve
    kharif = kn.EngineKnowledge("kharif", location=UNMAPPED).curves({"Castor", "Wheat"})
    assert kharif["Castor"].source == kn.DERIVED_CURVE_SOURCE
    assert kharif.get("Wheat") is None                            # out of season: not invented
    assert "Cumin" not in kn.EngineKnowledge("rabi").curves({"Cumin"})   # legacy: unchanged set


def test_derived_curve_dates_each_known_crop_within_a_week():
    """A field that grows exactly like a hand-made crop curve, fitted with the
    curve derived from that crop's season length only (season length off by
    10 %, as a pack range would be): the sowing comes back within 7 days."""
    sow = date(2026, 6, 20)
    days = [date(2026, 5, 1) + timedelta(days=i) for i in range(200)]
    for crop, c in rf.DEFAULT_CURVES.items():
        if c.perennial:
            continue
        das = np.array([(d - sow).days for d in days], float)
        z = np.where(das < 0, c.base, c.value(np.maximum(das, 0)))
        support = np.ones(len(days))
        derived = kn.derived_curve(crop, round(c.season_days * 1.10))
        fit = rf.fit_curve(days, z, support, derived, date(2026, 6, 1), date(2026, 7, 31))
        assert fit is not None and abs((fit.sowing - sow).days) <= 7, (crop, fit and fit.sowing)


# ---------------------------------------------------------------- naming from the village itself
def test_unlabelled_fields_are_named_from_the_villages_own_crops():
    kb = kn.EngineKnowledge("kharif", location=UNMAPPED)
    groups = kb.groups(kb.curves({"Groundnut", "Cotton"}))
    fields = [{"crop": "Groundnut"}] * 6 + [{"crop": "Soyabean"}] * 2 + [{"crop": "Cotton"}] * 4
    names = kb.group_names(fields, groups)
    assert names == {"short_season_kharif": "Groundnut", "long_season_kharif": "Cotton"}
    assert kb.group_names([{"crop": "Groundnut"}, {"crop": "Soyabean"}], groups) == {}   # too few to say
    assert kn.EngineKnowledge("kharif").group_names(fields, groups) is None             # legacy default
    group = {"status": "decided", "group": "short_season_kharif", "candidates": ["Groundnut", "Soyabean"],
             "best_rmse": 0.02, "next_group_rmse": 0.05}
    assert rf.local_kharif_name(group, names)["crop"] == "Groundnut"
    assert rf.local_kharif_name(group, {}) is None                # no village evidence: stays unnamed
    assert rf.local_kharif_name(group)["crop"] == "Soyabean"     # legacy


# ---------------------------------------------------------------- onset that works anywhere
def test_generic_onset_fires_on_a_wet_spell_and_skips_false_starts():
    rain = {date(2026, 6, 1) + timedelta(days=k): 0.0 for k in range(120)}
    rain[date(2026, 6, 5)] = rain[date(2026, 6, 6)] = 12.0       # false start: 3 dry weeks follow
    for k in range(30, 90):
        if k % 2 == 0:
            rain[date(2026, 6, 1) + timedelta(days=k)] = 11.0
    o = sw.monsoon_onset(rain, 2026, sw.GENERIC_ONSET_RULE)
    assert o.false_starts and o.false_starts[0] == date(2026, 6, 6)
    assert o.date == date(2026, 7, 3) and "wet spell" in o.note
    # Arid place: a real 24 mm wet spell on 26-27 July, then light showers. Never
    # 75 mm by mid-August, so a fixed 75 mm rule finds no season at all.
    arid = {date(2026, 6, 1) + timedelta(days=k): 0.0 for k in range(120)}
    arid[date(2026, 7, 26)] = arid[date(2026, 7, 27)] = 12.0
    for k in range(3, 40, 3):
        arid[date(2026, 7, 27) + timedelta(days=k)] = 3.0
    assert sw.monsoon_onset(arid, 2026, sw.DEFAULT_ONSET_RULE).date is None
    assert sw.monsoon_onset(arid, 2026, sw.GENERIC_ONSET_RULE).date == date(2026, 7, 27)


def test_soft_prior_lets_the_satellite_overrule_a_misplaced_onset():
    """Onset put a month late (wrong rule for the place); optical and radar both
    say mid-June. Hard prior drags sowing toward onset; the soft one does not."""
    cues = [sw.SowingCue("optical_fit", date(2026, 6, 15), 7.0), sw.SowingCue("radar", date(2026, 6, 17), 9.0)]
    late = sw.Onset(date(2026, 7, 15), 80.0)
    hard = sw.estimate("Cotton", (5, 7), 2026, late, cues)
    soft = sw.estimate("Cotton", (5, 7), 2026, late, cues, prior_floor=sw.GENERIC_ONSET_RULE.prior_floor)
    got_soft = soft.date or soft.p10
    assert abs((got_soft - date(2026, 6, 16)).days) <= 5
    got_hard = hard.date or hard.p10
    assert got_hard >= date(2026, 7, 8)                           # what the hard prior does


# ---------------------------------------------------------------- whole run, unmapped place
def test_unmapped_village_run_is_sensible_and_not_drastic(built):  # noqa: F811
    doc = _run(built, location=UNMAPPED)
    assert doc["knowledge"]["zone_id"] is None and doc["knowledge"]["matched_by"] == "none"
    assert doc["knowledge"]["crops"]["Cotton"]["scopes"] == ["Cotton@national:national"]
    assert doc["knowledge"]["onset_rule"]["source"] == "generic:agronomic_onset"
    # Same truth as test_raster_engine.village (rng 7): cotton ~14 Jun, soybean ~20 Jun.
    rng = np.random.default_rng(7)
    truth = {}
    for i in range(20):
        if i == 19:
            truth["f19"] = date(2026, 6, 22)
        elif i < 14:
            truth[f"f{i:02d}"] = date(2026, 6, 14) + timedelta(days=int(rng.integers(-5, 8)))
        elif i < 18:
            truth[f"f{i:02d}"] = date(2026, 6, 20) + timedelta(days=int(rng.integers(-4, 5)))
    errs = [abs((date.fromisoformat(r["sowing"]["date"]) - truth[r["field_id"]]).days)
            for r in doc["records"] if r["field_id"] in truth and r["sowing"].get("date")]
    assert len(errs) >= 14
    assert np.median(errs) <= 7 and max(errs) <= 15               # same bar as the legacy engine test
    # Risk windows come with the run, as windows (never detections), cotton only here.
    risk = doc["risk"]
    assert risk["by_field"] and "not a detection" in risk["note"]
    for wins in risk["by_field"].values():
        for w in wins:
            assert w["kind"] in ("pest_risk_window", "disease_risk_window")
            assert w["severity"] in ("moderate", "high")
