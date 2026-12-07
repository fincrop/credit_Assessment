"""Cloud gap filling for Sentinel-2 field images (Farm Monitoring).

Each cloudy date of a field is filled in two separate parts:

1. **Field level** - how green the field is overall on that date.
2. **Spatial pattern** - which patches of it are weaker or greener.

What is filled
--------------
Clouds come per pixel from the fetch (Cloud Score+ ``cs_cdf`` >= 0.6 and the
Sentinel-2 SCL classes for cloud, shadow, cirrus, snow and saturation are already
masked to NaN). Haze is handled separately: a pixel that passed the mask with a
low ``cs_cdf`` and reads clearly below the clear pixels is treated as cloudy.
A field-date is filled when it is

* cloudy, blank or partly blank (``partial`` below CLOUD_HEAVY, else ``heavy``), or
* ``invalid_optical``: a "clear" image that reads as bare soil while the crop is in
  season and the field is green on both sides, or a dip between two healthy
  dates that recovers.

At CLOUD_HEAVY (30 %) cloud or more, or for invalid optical, the whole field is
re-estimated; below that only the cloudy pixels are filled.

Field level
-----------
* The crop's reference curve at the field's days after sowing (season stretch
  applied), scaled to this field by its own clear looks.
* Blended with nearby clear dates of the same farm, each carried to the date
  along the curve's shape (up to TEMPORAL_MAX = 80 % weight).
* Weather adjusts it by a few percent (14-day rain against ET0).
* Radar: NDVI fitted per farm from Sentinel-1 VH (dB) and RVI on clear dates,
  at most RADAR_MAX = 30 % weight, skipped during germination, in dense canopy,
  or when it disagrees with the other estimates.
* Safety limits: no faster rise than the crop's maximum daily rise, no faster
  drop than a real crop can (stops false harvest calls), capped from the crop's
  peak, and never below the level that would invent severe stress.

Spatial fill
------------
When a clear image exists on both sides of the date (a season replayed after the
fact), each pixel's difference from the field average is interpolated in time
between the two. A patch both images show (same sign) is real field structure,
such as a bare or harvested strip, and keeps its full strength and its edges
(capped at PATTERN_CAP_CONFIRMED); a patch they disagree on is shrunk to 35 %.

With only the last clear image (a run about today), its pattern is checked
against the clear image before it; patches the two disagree on are shrunk to
35 %, and stressed zones are carried at 50 %, so a fill never spreads stress that
no later image confirms. The pattern is added
without changing the field average (re-centred on the farm's own pixels, which
also corrects for the image tile against the farm outline) and capped per pixel.
It fades from 30 days old and is not used after 45 days, or when the clear
image is in a different growth phase. Fallbacks: a smoothed radar pattern, then
a flat field at the field level.

Every fill carries its quality label and a confidence; stress, yield and the
crop's timing keep using real looks only, so a fill never becomes evidence.

The engine re-reads the whole season from the scene cache on every run, so the
"older clear images" are already on the same pixel grid; no realignment of
stored GeoTIFFs is needed here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Optional

import numpy as np

from src.raster import reference as rf

INDICES = ("ndvi", "ndre", "ndmi")
CLOUD_HEAVY = 0.30           # at or above: whole field re-estimated
HAZE_CS = 0.75               # cs_cdf below this on a "clear" pixel: hazy
HAZE_DROP = 0.08             # a hazy pixel this far below the clear mean is treated as cloud
BARE_NDVI = 0.22
EXPECT_GREEN = 0.40          # curve level above which a bare-looking image is suspect
DIP = 0.15                   # a dip this deep between agreeing neighbours is invalid optical
NEIGHBOUR_DAYS = 25
TEMPORAL_MAX = 0.80
TEMPORAL_SCALE_DAYS = 12.0
RADAR_MAX = 0.30
RADAR_MIN_PAIRS = 6
RADAR_MIN_R2 = 0.40
RADAR_PAIR_DAYS = 3
GERMINATION_DAS = 25
DENSE_CANOPY = 0.75
RADAR_DISAGREE = 0.15
WEATHER_MAX = 0.03
RATE_SAFETY = 1.5
MIN_DAILY_RATE = 0.01
SEVERE_FLOOR = 0.75          # never below this share of the expected level (unless the farm's own looks are lower)
PATTERN_SHRINK = 0.35
PATTERN_STRESS_KEEP = 0.50
PATTERN_STRESS_LEVEL = -0.10
PATTERN_CAP = 0.15
PATTERN_CAP_CONFIRMED = 0.45  # a patch seen on the clear images before and after the date
PATTERN_AGREE_MIN = 0.03      # |difference| on both sides above this, same sign: a confirmed patch
PATTERN_FADE_FROM = 30
PATTERN_MAX_AGE = 45
PATTERN_CLEAR_MIN = 0.90
RADAR_PATTERN_CAP = 0.10
RADAR_PATTERN_KEEP = 0.50


@dataclass
class FieldContext:
    field_id: str
    j: int                               # column in the engine's field series
    pixels: np.ndarray                   # bool (H, W): the farm's pixels on the grid
    curve: Optional[rf.CropCurve]
    sowing: Optional[date]
    stretch: float = 1.0
    end: Optional[date] = None           # last day to fill (harvest seen, or the run date)


@dataclass
class Fill:
    date: str
    field_id: str
    kind: str                            # partial | heavy | invalid_optical
    cloud_fraction: float
    haze_fraction: float
    confidence: float
    ndvi: float                          # field mean after the fill
    observed_ndvi: Optional[float]       # field mean of the clear pixels, when any
    expected_ndvi: Optional[float]       # the crop curve, scaled to the field
    das: Optional[int]
    spatial: str                         # pattern_both_sides | pattern | radar_shape | flat | clear_pixels
    parts: dict = field(default_factory=dict)
    limits: list = field(default_factory=list)

    def to_dict(self) -> dict:
        out = {k: getattr(self, k) for k in ("date", "kind", "cloud_fraction", "haze_fraction", "confidence",
                                            "ndvi", "observed_ndvi", "expected_ndvi", "das", "spatial",
                                            "parts", "limits")}
        for k in ("cloud_fraction", "haze_fraction", "confidence", "ndvi", "observed_ndvi", "expected_ndvi"):
            if isinstance(out[k], float):
                out[k] = round(out[k], 3)
        return out


@dataclass
class Imputation:
    images: dict = field(default_factory=dict)      # t -> {index: (H, W) filled image}
    fills: dict = field(default_factory=dict)       # field_id -> [Fill]
    quality: dict = field(default_factory=dict)     # t -> {field_id: {"kind", "confidence"}}


# ------------------------------------------------------------------ helpers
def _expected(curve: rf.CropCurve, das: float, stretch: float) -> float:
    return float(curve.value(np.array([das / max(stretch, 0.5)]))[0])


def _curve_rates(curve: rf.CropCurve, stretch: float) -> tuple[float, float]:
    """(max daily rise, max daily drop) of the stretched curve, with a safety margin."""
    das = np.arange(0, 400, dtype=float)
    v = curve.value(das / max(stretch, 0.5))
    d = np.diff(v)
    return (max(float(d.max()) * RATE_SAFETY, MIN_DAILY_RATE),
            max(float(-d.min()) * RATE_SAFETY, MIN_DAILY_RATE))


def _field_factor(obs: list[tuple[date, float]], curve: rf.CropCurve, sow: date, stretch: float) -> float:
    """This field against the reference: median clear/expected over looks where the curve is up."""
    r = []
    for d, v in obs:
        e = _expected(curve, (d - sow).days, stretch)
        if e > 0.30 and np.isfinite(v):
            r.append(v / e)
    return float(np.clip(np.median(r), 0.6, 1.4)) if len(r) >= 3 else 1.0


def _rvi(vh_db: float, vv_db: float) -> float:
    vh, vv = 10 ** (vh_db / 10), 10 ** (vv_db / 10)
    return float(4 * vh / (vv + vh)) if vv + vh > 0 else np.nan


def _nearest(dates: list[date], day: date, within: int) -> Optional[int]:
    best = None
    for i, d in enumerate(dates):
        dd = abs((d - day).days)
        if dd <= within and (best is None or dd < abs((dates[best] - day).days)):
            best = i
    return best


@dataclass
class _RadarFit:
    a: float
    b: float
    c: float
    r2: float

    def predict(self, vh_db: float, vv_db: float) -> float:
        return self.a + self.b * vh_db + self.c * _rvi(vh_db, vv_db)


def _fit_radar(obs: list[tuple[date, float]], r_dates: list[date], vh: np.ndarray, vv: np.ndarray) -> Optional[_RadarFit]:
    """NDVI ~ a + b * VH(dB) + c * RVI on the farm's own clear dates."""
    X, y = [], []
    for d, v in obs:
        k = _nearest(r_dates, d, RADAR_PAIR_DAYS)
        if k is None or not (np.isfinite(vh[k]) and np.isfinite(vv[k]) and np.isfinite(v)):
            continue
        X.append([1.0, float(vh[k]), _rvi(float(vh[k]), float(vv[k]))])
        y.append(v)
    if len(y) < RADAR_MIN_PAIRS:
        return None
    X, y = np.asarray(X), np.asarray(y)
    if not np.isfinite(X).all():
        return None
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    pred = X @ coef
    ss = float(((y - y.mean()) ** 2).sum())
    r2 = 1 - float(((y - pred) ** 2).sum()) / ss if ss > 0 else 0.0
    return _RadarFit(float(coef[0]), float(coef[1]), float(coef[2]), r2) if r2 >= RADAR_MIN_R2 else None


def _weather_adjust(weather: list, day: date, das: Optional[int]) -> float:
    """A few percent from the last 14 days' rain against ET0: dry spells pull the fill down."""
    if not weather or das is None or das < GERMINATION_DAS:
        return 0.0
    rain = et0 = 0.0
    n = 0
    for w in weather:
        if day - timedelta(days=14) < w.date <= day:
            rain += float(getattr(w, "rain_p50", 0.0) or 0.0)
            et0 += float(getattr(w, "et0", 0.0) or 0.0)
            n += 1
    if n < 7 or et0 <= 0:
        return 0.0
    deficit = (et0 - rain) / et0
    if deficit > 0.6:
        return -WEATHER_MAX * min((deficit - 0.6) / 0.4, 1.0)
    if rain > et0:
        return min(WEATHER_MAX / 3, 0.01 * rain / et0)
    return 0.0


def _phase(curve: rf.CropCurve, das: float, stretch: float) -> int:
    """-1 falling, 0 near the peak, +1 rising (for "same growth stage")."""
    d = _expected(curve, das + 3, stretch) - _expected(curve, das - 3, stretch)
    return 1 if d > 0.01 else -1 if d < -0.01 else 0


# ------------------------------------------------------------------ main
def impute(dates: list[date], idx: dict[str, np.ndarray], cs_cdf: Optional[np.ndarray],
           fields: list[FieldContext], obs_dates: list[date], series: dict[str, np.ndarray],
           weights: np.ndarray, radar: tuple, weather: list,
           s1_vh: Optional[np.ndarray] = None, s1_dates: Optional[list[date]] = None) -> Imputation:
    """Fill the cloudy Sentinel-2 dates of each field.

    ``dates``/``idx``: Sentinel-2 dates and index images (T, H, W), NaN = not clear.
    ``obs_dates``/``series``/``weights``: the engine's per-field series of real looks
    (Sentinel-2 and calibrated Landsat), used for the field level.
    ``radar``: (dates, field VH dB (R, N), field VV dB (R, N)).
    ``s1_vh``/``s1_dates``: per-pixel Sentinel-1 VH (linear) for the radar-pattern fallback.
    """
    out = Imputation()
    r_dates, r_vh, r_vv = radar
    nd = idx["ndvi"]
    T = nd.shape[0]
    clear_share = np.zeros((T, len(fields)), np.float32)
    clear_mean = np.full((T, len(fields)), np.nan, np.float32)
    for t in range(T):
        for k, fc in enumerate(fields):
            v = nd[t][fc.pixels]
            ok = np.isfinite(v)
            if v.size:
                clear_share[t, k] = ok.mean()
                if ok.any():
                    clear_mean[t, k] = float(v[ok].mean())

    for k, fc in enumerate(fields):
        if fc.curve is None or fc.sowing is None:
            continue
        j = fc.j
        end = fc.end or (dates[-1] if dates else None)
        real = [(d, float(series["ndvi"][i, j])) for i, d in enumerate(obs_dates)
                if weights[i, j] > 0 and np.isfinite(series["ndvi"][i, j])]
        factor = _field_factor(real, fc.curve, fc.sowing, fc.stretch)
        rise, drop = _curve_rates(fc.curve, fc.stretch)
        peak_cap = min(0.95, fc.curve.peak * factor + 0.05)
        rfit = _fit_radar(real, r_dates, r_vh[:, j], r_vv[:, j]) if len(r_dates) else None
        ratios = {name: [(d, float(series[name][i, j] / series["ndvi"][i, j]))
                         for i, d in enumerate(obs_dates)
                         if weights[i, j] > 0 and np.isfinite(series[name][i, j])
                         and np.isfinite(series["ndvi"][i, j]) and abs(series["ndvi"][i, j]) > 0.05]
                  for name in INDICES if name != "ndvi" and name in series}
        fills: list[Fill] = []
        for t, day in enumerate(dates):
            if day < fc.sowing or (end and day > end):
                continue
            das = (day - fc.sowing).days
            share = float(clear_share[t, k])
            cloud = 1.0 - share
            pix = fc.pixels
            v_now = nd[t][pix]
            clear_px = np.isfinite(v_now)
            haze = 0.0
            if cs_cdf is not None and clear_px.any():
                cs = cs_cdf[t][pix]
                hazy = clear_px & np.isfinite(cs) & (cs < HAZE_CS)
                if hazy.any() and (clear_px & ~hazy).any():
                    m_clean = float(v_now[clear_px & ~hazy].mean())
                    bad = hazy & (v_now < m_clean - HAZE_DROP)
                    haze = float(bad.mean())
                    clear_px = clear_px & ~bad
                    cloud = 1.0 - float(clear_px.mean())
            expected = min(_expected(fc.curve, das, fc.stretch) * factor, peak_cap)
            m_clear = float(v_now[clear_px].mean()) if clear_px.any() else None

            prev = [(d, v) for d, v in real if d < day and (day - d).days <= NEIGHBOUR_DAYS]
            nxt = [(d, v) for d, v in real if d > day and (d - day).days <= NEIGHBOUR_DAYS]
            kind = None
            if m_clear is not None and cloud < CLOUD_HEAVY:
                p = prev[-1][1] if prev else None
                q = nxt[0][1] if nxt else None
                bare_but_green = (m_clear < BARE_NDVI and expected > EXPECT_GREEN
                                  and p is not None and q is not None and p > 0.35 and q > 0.35)
                dip = (p is not None and q is not None and abs(p - q) < 0.12
                       and m_clear < min(p, q) - DIP)
                if bare_but_green or dip:
                    kind = "invalid_optical"
            if kind is None:
                if cloud <= 0.0:
                    continue
                kind = "heavy" if cloud >= CLOUD_HEAVY or m_clear is None else "partial"

            fill, images = _fill_one(
                t, day, das, kind, cloud, haze, fc, idx, nd, clear_px, m_clear, expected, prev, nxt,
                real, factor, rise, drop, peak_cap, rfit, r_dates, r_vh[:, j] if len(r_dates) else None,
                r_vv[:, j] if len(r_dates) else None, weather, dates, clear_share[:, k], ratios,
                s1_vh, s1_dates)
            fills.append(fill)
            slot = out.images.setdefault(t, {name: idx[name][t].copy() for name in INDICES if name in idx})
            for name, img in images.items():
                slot[name][pix] = img
            out.quality.setdefault(t, {})[fc.field_id] = {"kind": kind, "confidence": round(fill.confidence, 3)}
        if fills:
            out.fills[fc.field_id] = fills
    return out


def _fill_one(t, day, das, kind, cloud, haze, fc, idx, nd, clear_px, m_clear, expected, prev, nxt, real,
              factor, rise, drop, peak_cap, rfit, r_dates, r_vh, r_vv, weather, dates, share_col, ratios,
              s1_vh, s1_dates):
    pix = fc.pixels
    v_now = nd[t][pix]
    parts: dict[str, Any] = {"curve": round(expected, 3), "field_factor": round(factor, 3)}
    limits: list[str] = []
    whole = kind != "partial"

    # ---- field level
    if whole:
        est, wsum = 0.0, 0.0
        for d, v in prev[-2:] + nxt[:2]:
            e_k = min(_expected(fc.curve, (d - fc.sowing).days, fc.stretch) * factor, peak_cap)
            if e_k <= 0.15:
                continue
            w = float(np.exp(-abs((d - day).days) / TEMPORAL_SCALE_DAYS))
            est += w * v * (expected / e_k)
            wsum += w
        alpha = TEMPORAL_MAX * (1 - np.exp(-wsum)) if wsum > 0 else 0.0
        temporal = est / wsum if wsum > 0 else None
        level = alpha * temporal + (1 - alpha) * expected if temporal is not None else expected
        parts.update(temporal=None if temporal is None else round(temporal, 3), temporal_weight=round(float(alpha), 3))
        adj = _weather_adjust(weather, day, das)
        level *= 1 + adj
        parts["weather_adjust"] = round(adj, 3)
        beta = 0.0
        if rfit is not None and r_vh is not None:
            k = _nearest(r_dates, day, RADAR_PAIR_DAYS)
            if k is not None and np.isfinite(r_vh[k]) and np.isfinite(r_vv[k]):
                radar = rfit.predict(float(r_vh[k]), float(r_vv[k]))
                why = ("germination" if das < GERMINATION_DAS else "dense canopy" if level > DENSE_CANOPY
                       else "disagrees" if abs(radar - level) > RADAR_DISAGREE else None)
                if why is None:
                    beta = RADAR_MAX * min(1.0, rfit.r2 / 0.7)
                    level = (1 - beta) * level + beta * radar
                parts.update(radar=round(radar, 3), radar_weight=round(beta, 3), radar_r2=round(rfit.r2, 3),
                             radar_skipped=why)
        # safety limits against the last real look
        if prev:
            d0, v0 = prev[-1]
            dt = max((day - d0).days, 1)
            if level > v0 + rise * dt:
                level, _ = v0 + rise * dt, limits.append("max_rise")
            if level < v0 - drop * dt:
                level, _ = v0 - drop * dt, limits.append("max_drop")
        if level > peak_cap:
            level, _ = peak_cap, limits.append("peak_cap")
        floor = SEVERE_FLOOR * expected
        if temporal is not None:
            floor = min(floor, temporal)
        if level < floor:
            level, _ = floor, limits.append("no_invented_stress")
    else:
        level = m_clear

    # ---- spatial pattern
    pattern, spatial, age = _pattern(t, day, das, fc, nd, dates, share_col)
    if pattern is None and whole:
        pattern = _radar_pattern(day, fc, s1_vh, s1_dates, rfit)
        spatial = "radar_shape" if pattern is not None else "flat"
    elif pattern is None:
        spatial = "clear_pixels"

    img = v_now.astype(np.float32).copy()
    if whole:
        base = np.full(v_now.shape, level, np.float32)
        img = base + (pattern if pattern is not None else 0.0)
        img = np.clip(img, -0.1, 0.95)
        img += np.float32(level - float(img.mean()))          # keep the farm's own average exact
        img = np.clip(img, -0.1, 0.95)
    else:
        fill_px = ~clear_px
        if pattern is not None and clear_px.any():
            off = float(m_clear - pattern[clear_px].mean())
            img[fill_px] = pattern[fill_px] + off
        else:
            img[fill_px] = m_clear
    mean_after = float(np.nanmean(img))

    images = {"ndvi": img}
    for name, pairs in ratios.items():
        near = min(pairs, key=lambda p: abs((p[0] - day).days)) if pairs else None
        if near is None:
            continue
        other = idx[name][t][pix].astype(np.float32).copy()
        filled = img * np.float32(near[1])
        if whole:
            other = filled
        else:
            other[~clear_px] = filled[~clear_px]
        images[name] = other

    if whole:
        alpha = parts.get("temporal_weight", 0.0) or 0.0
        conf = 0.25 + 0.45 * alpha + (0.1 if parts.get("radar_weight") else 0.0) \
            + (0.1 if spatial in ("pattern", "pattern_both_sides") else 0.0) - (0.1 if limits else 0.0)
        if kind == "invalid_optical":
            conf *= 0.9
        conf = float(np.clip(conf, 0.15, 0.85))
    else:
        conf = float(np.clip(0.9 - cloud - 0.5 * haze, 0.4, 0.9))
    if age is not None:
        parts["pattern_age_days"] = age
    fill = Fill(date=day.isoformat(), field_id=fc.field_id, kind=kind, cloud_fraction=float(cloud),
                haze_fraction=float(haze), confidence=conf, ndvi=mean_after, observed_ndvi=m_clear,
                expected_ndvi=float(expected), das=das, spatial=spatial, parts=parts, limits=limits)
    return fill, images


def _clear_anomaly(s, fc, nd):
    a = nd[s][fc.pixels]
    ok = np.isfinite(a)
    if ok.mean() < PATTERN_CLEAR_MIN:
        return None
    return np.where(ok, a - np.nanmean(a), 0.0).astype(np.float32)


def _pattern(t, day, das, fc, nd, dates, share_col):
    """Pixel anomaly from the clear images around the date (see the module notes)."""
    def usable(s):
        age = abs((day - dates[s]).days)
        return (share_col[s] >= PATTERN_CLEAR_MIN and age <= PATTERN_MAX_AGE
                and _phase(fc.curve, (dates[s] - fc.sowing).days, fc.stretch) == _phase(fc.curve, das, fc.stretch))

    before = [s for s in range(t - 1, -1, -1) if share_col[s] >= PATTERN_CLEAR_MIN]
    after = next((s for s in range(t + 1, len(dates)) if usable(s)), None)
    last = before[0] if before else None
    age = (day - dates[last]).days if last is not None else None

    # ---- clear images on both sides: interpolate, keep confirmed patches whole
    if last is not None and usable(last) and after is not None:
        a_l, a_n = _clear_anomaly(last, fc, nd), _clear_anomaly(after, fc, nd)
        if a_l is not None and a_n is not None:
            w = (day - dates[last]).days / max((dates[after] - dates[last]).days, 1)
            a = ((1 - w) * a_l + w * a_n).astype(np.float32)
            confirmed = (np.sign(a_l) == np.sign(a_n)) & (np.abs(a_l) > PATTERN_AGREE_MIN) & (np.abs(a_n) > PATTERN_AGREE_MIN)
            a = np.where(confirmed, np.clip(a, -PATTERN_CAP_CONFIRMED, PATTERN_CAP_CONFIRMED),
                         np.clip(a * PATTERN_SHRINK, -PATTERN_CAP, PATTERN_CAP)).astype(np.float32)
            return (a - a.mean()).astype(np.float32), "pattern_both_sides", age

    # ---- the last clear image only (a run about today), or only the next one
    src = last if last is not None and usable(last) else after
    if src is None:
        return None, None, age
    age = abs((day - dates[src]).days)
    a = _clear_anomaly(src, fc, nd)
    if a is None:
        return None, None, age
    step = -1 if src < t else 1
    check = next((s for s in range(src + step, -1 if step < 0 else len(dates), step)
                  if share_col[s] >= PATTERN_CLEAR_MIN), None)
    if check is not None:
        a_c = nd[check][fc.pixels]
        a_c = np.where(np.isfinite(a_c), a_c - np.nanmean(a_c), np.nan)
        disagree = ~np.isfinite(a_c) | (np.sign(a_c) != np.sign(a)) | (np.abs(a_c - a) > 0.10)
        a = np.where(disagree, a * PATTERN_SHRINK, a).astype(np.float32)
    a = np.where(a < PATTERN_STRESS_LEVEL, a * PATTERN_STRESS_KEEP, a).astype(np.float32)
    a = np.clip(a, -PATTERN_CAP, PATTERN_CAP)
    fade = 1.0 if age <= PATTERN_FADE_FROM else max(0.0, (PATTERN_MAX_AGE - age) / (PATTERN_MAX_AGE - PATTERN_FADE_FROM))
    a = (a - a.mean()) * np.float32(fade)
    return a.astype(np.float32), "pattern", age


def _radar_pattern(day, fc, s1_vh, s1_dates, rfit):
    """A smoothed radar shape: VH (dB) anomaly within the farm, through the farm's radar slope."""
    if s1_vh is None or not s1_dates or rfit is None or rfit.b == 0:
        return None
    k = _nearest(s1_dates, day, RADAR_PAIR_DAYS)
    if k is None:
        return None
    from scipy.ndimage import uniform_filter

    vh = s1_vh[k]
    lin = np.where(np.isfinite(vh) & (vh > 0), vh, 0.0)
    cnt = uniform_filter((lin > 0).astype(float), 3)
    with np.errstate(invalid="ignore", divide="ignore"):
        db = 10 * np.log10(uniform_filter(lin, 3) / cnt)
    v = db[fc.pixels]
    if not np.isfinite(v).any():
        return None
    a = np.where(np.isfinite(v), (v - np.nanmean(v)) * rfit.b, 0.0)
    a = np.clip(a, -RADAR_PATTERN_CAP, RADAR_PATTERN_CAP) * RADAR_PATTERN_KEEP
    return (a - a.mean()).astype(np.float32)
