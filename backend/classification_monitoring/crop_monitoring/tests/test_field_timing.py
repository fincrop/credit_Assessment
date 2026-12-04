"""Stage and harvest timing follow the crop's typical season (pack calendar), and a
farm-record sowing dates a green-up that was never seen over bare soil.

Found on the Dec 2026 test farms: groundnut uprooted ~100 DAS and maize senescing
~95-110 DAS were timed by hand-set curves whose canopy lasts ~135 / ~122 days, so
harvest windows ran 3-4 weeks late. Legacy (no-location) runs keep the curve length.
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.raster import engine  # noqa: E402
from src.raster import knowledge as kn  # noqa: E402
from src.raster import reference as rf  # noqa: E402

SOW = date(2026, 7, 1)
GUJARAT = kn.EngineKnowledge("kharif", None, {"state": "Gujarat"})
LEGACY = kn.EngineKnowledge("kharif")


def test_harvest_window_uses_the_pack_season_length_outside_legacy_runs():
    curve = rf.DEFAULT_CURVES["Maize"]                     # canopy ~122 days
    assert GUJARAT.season_length("Maize") == 100.0          # pack calendar median
    w = engine._harvest_window("Maize", SOW, 1.0, curve, GUJARAT)
    assert w["start"] == (SOW + timedelta(days=88)).isoformat()
    assert w["end"] == (SOW + timedelta(days=112)).isoformat()


def test_legacy_runs_keep_the_curve_length():
    assert LEGACY.season_length("Maize") is None
    curve = rf.DEFAULT_CURVES["Maize"]
    w = engine._harvest_window("Maize", SOW, 1.0, curve, LEGACY)
    centre = int(curve.season_days)
    assert w["start"] == (SOW + timedelta(days=centre - 12)).isoformat()


def test_groundnut_at_100_days_is_near_maturity_not_mid_pod_fill():
    curve = GUJARAT.curves(["Groundnut"])["Groundnut"]
    assert curve.season_days < 120                          # national curve now ends with the crop
    assert engine._crop_stage(GUJARAT, "Groundnut", SOW, SOW + timedelta(days=100), 1.0, curve, False) == "maturity"


def test_record_dates_a_green_up_never_seen_over_bare_soil():
    days = [date(2026, 5, 11) + timedelta(days=k) for k in range(180)]
    ndvi = np.full(180, 0.32)                               # weeds / residue before sowing, never bare
    ndvi[60:] = np.linspace(0.30, 0.78, 120)                 # a clear canopy rise after the declared date
    peak = int(np.argmax(ndvi))
    assert engine._rise_after_record(days, ndvi, date(2026, 6, 10), peak)
    flat = np.full(180, 0.34)                               # no crop cycle: a record cannot invent one
    assert not engine._rise_after_record(days, flat, date(2026, 6, 10), int(np.argmax(flat)))
    assert not engine._rise_after_record(days, ndvi, date(2027, 1, 1), peak)    # date outside the window


def test_telangana_cotton_picking_ends_in_december():
    kb = kn.EngineKnowledge("kharif", None, {"state": "Telangana"})
    for sow in (date(2026, 6, 16), date(2026, 7, 20)):
        w = kn.harvest_window(kb.harvest_rule("Cotton"), sow, 1.0, None)
        assert "2026-10-15" <= w["start"] and w["end"] <= "2026-12-31"


def test_harvest_is_dated_from_the_look_that_shows_the_canopy_gone():
    from src.raster import phenology as ph
    day0 = date(2026, 6, 1)
    looks = [day0 + timedelta(days=k) for k in (0, 20, 60, 90, 99, 102, 104, 111, 120)]
    ndvi = np.array([0.15, 0.20, 0.80, 0.90, 0.84, 0.53, 0.36, 0.25, 0.20])[:, None]
    weight = np.ones_like(ndvi)
    peak_i, base, amp = np.array([90]), np.array([0.15]), np.array([0.75])
    smoothed_crossing = np.array([120])                    # the smoothed curve's late answer
    out = ph._harvest_from_looks(looks, ndvi, weight, day0, peak_i, base, amp, smoothed_crossing)
    assert out[0] == 104                                     # 0.36 <= 0.15 + 0.5 * 0.75
    none = ph._harvest_from_looks(looks, ndvi, weight, day0, peak_i, base, amp, np.array([-1]))
    assert none[0] == -1                                     # no harvest unless the curve confirms it


def test_timing_fit_cannot_start_before_the_field_was_last_seen_bare():
    days = [date(2026, 5, 1) + timedelta(days=k) for k in range(200)]
    curve = rf.DEFAULT_CURVES["Cotton"]
    declared = date(2026, 6, 28)
    # A fast, irrigated canopy: the reference shifted 26 days earlier fits it best.
    z = curve.value(np.array([(d - (declared - timedelta(days=26))).days for d in days], float))
    sup = np.ones(len(days))
    free = engine._adapt_timing(days, z, sup, curve, declared, date(2026, 11, 30))
    bound = engine._adapt_timing(days, z, sup, curve, declared, date(2026, 11, 30), bare_until=declared)
    assert free["shift_days"] < -20
    assert bound["shift_days"] >= -engine.ADAPT_EMERGENCE_DAYS
