"""Cloud gap filling: field level + spatial pattern, quality labels and safety limits."""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.raster import impute as im  # noqa: E402
from src.raster import reference as rf  # noqa: E402

SOW = date(2026, 6, 15)
CURVE = rf.DEFAULT_CURVES["Maize"]
H = W_ = 12
PIX = np.zeros((H, W_), bool)
PIX[2:10, 2:10] = True                    # the farm: 64 pixels
PATTERN = np.zeros((H, W_), np.float32)
PATTERN[2:10, 2:6] = 0.05                 # a greener west half, a weaker east half
PATTERN[2:10, 6:10] = -0.05


def _world(cloudy: dict, bare: tuple = ()):
    """S2 every 5 days; field NDVI follows the maize curve; ``cloudy``: day index -> cloud share."""
    dates = [SOW + timedelta(days=5 * k) for k in range(1, 22)]
    T = len(dates)
    nd = np.full((T, H, W_), np.nan, np.float32)
    for t, d in enumerate(dates):
        level = float(CURVE.value(np.array([(d - SOW).days]))[0])
        img = np.where(PIX, level + PATTERN, np.nan).astype(np.float32)
        if t in bare:
            img = np.where(PIX, 0.15, np.nan).astype(np.float32)
        share = cloudy.get(t, 0.0)
        if share:
            rows = int(round(share * 8))
            img[2:2 + rows, 2:10] = np.nan                  # cloud over the top rows
        nd[t] = img
    idx = {"ndvi": nd, "ndre": nd * 0.6, "ndmi": nd * 0.4}
    # The engine's per-field series of real looks (clear share >= 0.5).
    obs, vals = [], []
    for t, d in enumerate(dates):
        v = nd[t][PIX]
        if np.isfinite(v).mean() >= 0.5 and t not in bare:
            obs.append(d)
            vals.append(float(np.nanmean(v)))
    series = {k: np.array(vals, np.float32)[:, None] * f for k, f in (("ndvi", 1.0), ("ndre", 0.6), ("ndmi", 0.4))}
    weights = np.ones((len(obs), 1), np.float32)
    ctx = im.FieldContext("f1", 0, PIX, CURVE, SOW, 1.0, dates[-1])
    radar = ([], np.zeros((0, 1), np.float32), np.zeros((0, 1), np.float32))
    return dates, idx, ctx, obs, series, weights, radar


def _run(cloudy, bare=()):
    dates, idx, ctx, obs, series, weights, radar = _world(cloudy, bare)
    res = im.impute(dates, idx, None, [ctx], obs, series, weights, radar, [])
    return dates, idx, res


def test_heavy_cloud_date_is_re_estimated_with_the_pattern_of_the_last_clear_image():
    dates, idx, res = _run({8: 1.0})
    fill = {f.date: f for f in res.fills["f1"]}[dates[8].isoformat()]
    truth = float(CURVE.value(np.array([(dates[8] - SOW).days]))[0])
    assert fill.kind == "heavy" and fill.spatial == "pattern_both_sides"
    assert abs(fill.ndvi - truth) < 0.05                        # field level from the curve and neighbours
    img = res.images[8]["ndvi"]
    west, east = img[2:10, 2:6].mean(), img[2:10, 6:10].mean()
    assert west > east                                         # the weaker east half is carried
    assert abs(float(img[PIX].mean()) - fill.ndvi) < 1e-4       # the pattern does not move the farm average
    assert 0.15 <= fill.confidence <= 0.85
    assert res.quality[8]["f1"]["kind"] == "heavy"


def test_partial_cloud_fills_only_the_cloudy_pixels():
    dates, idx, res = _run({8: 0.25})
    fill = {f.date: f for f in res.fills["f1"]}[dates[8].isoformat()]
    assert fill.kind == "partial"
    img = res.images[8]["ndvi"]
    clear_rows = slice(4, 10)                                   # rows not under the cloud
    assert np.allclose(img[clear_rows, 2:10], idx["ndvi"][8][clear_rows, 2:10])
    assert np.isfinite(img[PIX]).all()
    assert np.isfinite(res.images[8]["ndre"][PIX]).all()


def test_a_bare_looking_clear_image_between_green_dates_is_invalid_optical():
    dates, idx, res = _run({}, bare=(9,))
    fill = {f.date: f for f in res.fills["f1"]}[dates[9].isoformat()]
    assert fill.kind == "invalid_optical"
    assert fill.ndvi > 0.5 and fill.observed_ndvi < 0.2


def test_clear_dates_are_left_alone():
    dates, idx, res = _run({})
    assert "f1" not in res.fills and not res.images


def test_a_fill_never_drops_faster_than_a_crop_or_invents_severe_stress():
    # Neighbours and the curve say the canopy is full; the fill may not collapse.
    dates, idx, ctx, obs, series, weights, radar = _world({10: 1.0})
    expected = float(CURVE.value(np.array([(dates[10] - SOW).days]))[0])
    res = im.impute(dates, idx, None, [ctx], obs, series, weights, radar, [])
    fill = {f.date: f for f in res.fills["f1"]}[dates[10].isoformat()]
    assert fill.ndvi >= im.SEVERE_FLOOR * expected - 1e-6


def test_old_pattern_is_not_used():
    # Clouds from day index 3 on: the last clear image grows older than 45 days.
    cloudy = {t: 1.0 for t in range(3, 21)}
    dates, idx, res = _run(cloudy)
    late = {f.date: f for f in res.fills["f1"]}[dates[15].isoformat()]
    assert late.spatial in ("flat", "radar_shape")


def test_a_bare_patch_seen_before_and_after_keeps_its_depth_and_edges():
    # A bare strip (NDVI 0.2) in the east half on every clear date; date 8 is fully cloudy.
    dates, idx, ctx, obs, series, weights, radar = _world({8: 1.0})
    nd = idx["ndvi"]
    for t in range(len(dates)):
        if t != 8:
            nd[t][2:10, 6:10] = 0.2
    idx = {"ndvi": nd, "ndre": nd * 0.6, "ndmi": nd * 0.4}
    res = im.impute(dates, idx, None, [ctx], obs, series, weights, radar, [])
    img = res.images[8]["ndvi"]
    west, east = float(img[2:10, 2:6].mean()), float(img[2:10, 6:10].mean())
    clear_gap = float(nd[7][2:10, 2:6].mean() - nd[7][2:10, 6:10].mean())
    assert west - east > 0.75 * min(clear_gap, 2 * im.PATTERN_CAP_CONFIRMED)  # not flattened (green side meets the 0.95 ceiling)
    assert np.allclose(img[2:10, 6:10], img[2, 6], atol=0.02)                  # the strip stays one flat patch


def test_with_only_the_last_clear_image_stress_is_still_damped():
    # Run about today: no clear image after the cloudy date.
    dates, idx, ctx, obs, series, weights, radar = _world({20: 1.0})
    nd = idx["ndvi"]
    nd[19][2:10, 6:10] -= 0.3                                    # a weak patch on the last clear date only
    res = im.impute(dates, {"ndvi": nd, "ndre": nd * 0.6, "ndmi": nd * 0.4}, None, [ctx], obs, series, weights, radar, [])
    fill = {f.date: f for f in res.fills["f1"]}[dates[20].isoformat()]
    img = res.images[20]["ndvi"]
    assert fill.spatial == "pattern"
    assert float(img[2:10, 2:6].mean() - img[2:10, 6:10].mean()) <= 2 * im.PATTERN_CAP + 1e-6
