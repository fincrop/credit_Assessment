"""S18 boundary check: one synthetic case per status (docs/deep-research-report-reviewed.md section 6.6)."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from fi_core import boundary as bc

START = date(2026, 6, 1)
DATES = [START + timedelta(days=5 * i) for i in range(32)]           # 155 days of clear looks
AS_OF = DATES[-1]
SOWN = START + timedelta(days=10)
H = W = 24
INSIDE = np.zeros((H, W), bool)
INSIDE[6:18, 6:18] = True                                             # 12 x 12 = 144 px drawn field
RING = np.zeros((H, W), bool)
RING[3:21, 3:21] = True
RING &= ~INSIDE


def crop_curve(shift_days: int = 0) -> np.ndarray:
    t = np.array([(d - START).days - shift_days for d in DATES], float)
    rise = 1 / (1 + np.exp(-(t - 45) / 7))
    fall = 1 / (1 + np.exp((t - 120) / 8))
    return 0.15 + 0.65 * rise * fall


FALLOW = np.full(len(DATES), 0.18)
TREES = np.full(len(DATES), 0.72)


def stack(paint) -> np.ndarray:
    """(T, H, W): fallow everywhere, then paint(cube) sets crop areas."""
    cube = np.repeat(FALLOW[:, None, None], H, 1).repeat(W, 2).copy()
    paint(cube)
    rng = np.random.default_rng(1)
    cube += rng.normal(0, 0.01, cube.shape)
    return cube


def run(cube, **kw):
    return bc.check(DATES, cube, INSIDE, RING, as_of=AS_OF, sowing=SOWN, **kw)


def test_consistent_field():
    def paint(c):
        c[:, 6:18, 6:18] = crop_curve()[:, None, None]
    r = run(stack(paint))
    assert r.status == "consistent" and r.suggested is None
    assert r.shares["main"] == 1.0 and r.effective_pixels == 144


def test_two_sowing_dates_are_zones_not_stress():
    def paint(c):
        c[:, 6:18, 6:12] = crop_curve()[:, None, None]
        c[:, 6:18, 12:18] = crop_curve(30)[:, None, None]
    r = run(stack(paint))
    assert r.status == "mixed_sowing" and r.suggested is None
    kinds = {z["kind"]: z for z in r.zones}
    assert set(kinds) == {"main", "second_sowing"} and kinds["second_sowing"]["share"] == 0.5


def test_foreign_strip_inside_the_line():
    def paint(c):
        c[:, 6:18, 6:14] = crop_curve()[:, None, None]
        c[:, 6:18, 14:18] = TREES[:, None, None]                      # bund trees / orchard edge
    r = run(stack(paint))
    assert r.status == "foreign_area"
    assert r.shares["non_crop"] == pytest.approx(4 / 12, abs=0.01)
    assert r.suggested.sum() == 12 * 8 and not r.suggested[:, 14:18].any()


def test_field_runs_past_the_line():
    def paint(c):
        c[:, 6:18, 6:21] = crop_curve()[:, None, None]                 # crop continues 3 columns east
    r = run(stack(paint))
    assert r.status == "extends_beyond"
    assert r.extension_pixels >= 8 and r.suggested[6:18, 18:21].all()


def test_gps_shift_is_displaced():
    def paint(c):
        c[:, 8:20, 6:18] = crop_curve()[:, None, None]                 # real field 20 m south of the line
    r = run(stack(paint))
    assert r.status == "displaced" and r.shift_px == (2, 0)
    assert r.suggested[8:20, 6:18].all() and r.suggested.sum() == 144


def test_gates_and_mismatch():
    def paint(c):
        c[:, 6:18, 6:18] = crop_curve()[:, None, None]
    cube = stack(paint)
    early = bc.check(DATES, cube, INSIDE, RING, as_of=SOWN + timedelta(days=20), sowing=SOWN)
    assert early.status == "too_early"
    small = bc.check(DATES, cube, INSIDE, RING, as_of=AS_OF, sowing=SOWN, pixel_class="village_context")
    assert small.status == "not_assessed"
    assert run(cube, crop_disputed=True).status == "mismatch"
    cloudy = cube.copy()
    cloudy[3:] = np.nan                                                # only three clear looks
    assert bc.check(DATES, cloudy, INSIDE, RING, as_of=AS_OF, sowing=SOWN).status == "insufficient_data"
    bare = stack(lambda c: None)
    assert run(bare).status == "mismatch"


def test_field_scalar_never_splits_cohorts():
    def paint(c):
        c[:, 6:18, 6:12] = crop_curve()[:, None, None]
        c[:, 6:18, 12:18] = crop_curve(30)[:, None, None]
    r = run(stack(paint), pixel_class="field_scalar")
    assert r.status != "mixed_sowing" and not r.zones


def test_thresholds_come_from_knowledge():
    p = bc.params()
    assert p["cohort_gap_days"] == 21 and p["_status"] == "template" and p["_source"] == "TEMPLATE-BOUNDARY-CHECK"


def test_noisy_cloudy_good_field_is_not_flagged():
    """False alarms cost reviewers' time: a correct field under random cloud and noise stays consistent."""
    def paint(c):
        c[:, 6:18, 6:18] = crop_curve()[:, None, None]
    cube = stack(paint)
    rng = np.random.default_rng(42)
    cube += rng.normal(0, 0.03, cube.shape)
    cube[rng.random(cube.shape) < 0.30] = np.nan
    r = run(cube)
    assert r.status == "consistent", (r.status, r.shares, r.shift_gain)


def test_neighbour_same_crop_sown_later_is_adjoining_not_extension():
    """D-6: a neighbour's field of the same crop, sown about a week later, is not "the field continues"."""
    def paint(c):
        c[:, 6:18, 6:18] = crop_curve()[:, None, None]
        c[:, 6:18, 18:21] = crop_curve(8)[:, None, None]               # neighbour, 8 days later
    r = run(stack(paint))
    assert r.status != "extends_beyond"
    assert r.extension_pixels == 0 and r.adjoining_pixels >= 8
    assert (r.labels[6:18, 18:21] == bc.ADJOINING).all()
    assert r.summary()["adjoining_pixels"] == r.adjoining_pixels


def test_small_outside_patch_is_adjoining_not_extension():
    """D-6: a strip under extend_min_share of the field is not enough to call the field larger."""
    def paint(c):
        c[:, 6:18, 6:18] = crop_curve()[:, None, None]
        c[:, 6:16, 18:19] = crop_curve()[:, None, None]                # 10 px, about 7% of the field
    r = run(stack(paint))
    assert r.status != "extends_beyond" and r.adjoining_pixels == 10
