"""Cotton stages follow the crop's clock (days after sowing) and its picking schedule, not the NDVI tail."""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.raster import engine  # noqa: E402
from src.raster import knowledge as kn  # noqa: E402
from src.raster import reference as rf  # noqa: E402

SOW = date(2026, 7, 1)
MH = kn.EngineKnowledge("kharif", None, {"state": "Maharashtra", "district": "Beed"})
NATIONAL = kn.EngineKnowledge("kharif", None, {})
CURVE = rf.DEFAULT_CURVES["Cotton"]


@pytest.mark.parametrize("das, stage", [
    (5, "emergence"), (25, "vegetative"), (50, "squaring"), (75, "flowering"),
    (100, "boll_development"), (125, "boll_opening"),
])
def test_stage_by_days_after_sowing(das, stage):
    assert engine._crop_stage(NATIONAL, "Cotton", SOW, SOW + timedelta(days=das), 1.0, CURVE, False) == stage


def test_83_days_is_flowering_not_vegetative():
    """The reported bug: the MH curve's 269-day NDVI season made 83 DAS look vegetative."""
    mh_curve = MH.curves({"Cotton"})["Cotton"]
    assert mh_curve.season_days > 250
    assert engine._crop_stage(MH, "Cotton", SOW, SOW + timedelta(days=83), 1.0, mh_curve, False) == "flowering"


def test_slower_fields_reach_stages_later():
    day = SOW + timedelta(days=65)
    assert engine._crop_stage(NATIONAL, "Cotton", SOW, day, 1.0, CURVE, False) == "flowering"
    assert engine._crop_stage(NATIONAL, "Cotton", SOW, day, 1.15, CURVE, False) == "squaring"   # 65 / 1.15 = 57


def test_picking_runs_through_the_window_and_ndvi_drop_is_not_harvest():
    rule = MH.harvest_rule("Cotton")
    window = kn.harvest_window(rule, SOW, 1.0, CURVE)
    start, end = date.fromisoformat(window["start"]), date.fromisoformat(window["end"])
    assert start >= date(2026, 10, 1) and end <= date(2027, 1, 31)           # Marathwada: Oct - Jan
    mid = start + timedelta(days=20)
    assert engine._crop_stage(MH, "Cotton", SOW, mid, 1.0, CURVE, harvested=True) == "picking"
    assert engine._crop_stage(MH, "Cotton", SOW, end + timedelta(days=1), 1.0, CURVE, False) == "harvested"


def test_pick_schedule_every_25_days_with_status():
    rule = MH.harvest_rule("Cotton")
    picks = kn.pick_schedule(rule, SOW, 1.0, as_of=date(2026, 12, 1))
    dates = [date.fromisoformat(p["expected"]) for p in picks]
    assert 2 <= len(picks) <= int(rule["max_picks"])
    assert all((b - a).days == int(rule["pick_interval_days"]) for a, b in zip(dates, dates[1:]))
    assert dates[0] == SOW + timedelta(days=int(rule["first_pick_das"]))
    assert picks[0]["status"] == "done" and picks[-1]["status"] == "upcoming"
    assert kn.pick_schedule({"kind": "single"}, SOW, 1.0, date(2026, 12, 1)) == []


def test_saurashtra_picks_end_in_december():
    gj = kn.EngineKnowledge("kharif", None, {"state": "Gujarat", "district": "Rajkot"})
    picks = kn.pick_schedule(gj.harvest_rule("Cotton"), SOW, 1.0, as_of=date(2026, 10, 1))
    assert picks and max(date.fromisoformat(p["expected"]) for p in picks) <= date(2026, 12, 31)


def test_cotton_pest_rules_use_the_new_stage_names():
    names = {name for _, _, name in NATIONAL.stage_das_bands("Cotton")} | {"picking"}
    rules = NATIONAL.risk_rules("Cotton")
    for rule in rules:
        if rule["id"].startswith("CTN-"):                       # the cotton pack's own rules
            assert set(rule.get("stages") or ()) <= names, rule["id"]
        elif rule.get("stages"):                                # generic rules also reach cotton's stages
            assert set(rule["stages"]) & names, rule["id"]
    assert NATIONAL.check_until_das("Cotton") == 120 and NATIONAL.check_until_das("Soyabean") is None


def test_canopy_decline_is_expected_from_boll_opening():
    assert engine._expected_senescence_das(MH, "Cotton") == 120
    assert engine._expected_senescence_das(MH, "Soyabean") is None
