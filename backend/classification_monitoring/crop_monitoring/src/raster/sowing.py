"""Sowing date: monsoon-onset prior x optical curve fit x radar emergence.

What replaced what (Dhaswadi audit, plan §5.3):

  * The calendar prior no longer widens itself around whatever the cue says
    (old sowing.py:263-267). The prior is fixed before any satellite cue is read.
  * Rainfed kharif sowing follows the monsoon. The prior is anchored on onset:
    the first day cumulative rain since 1 June reaches ONSET_MM without a
    false start (a dry spell of DRY_SPELL_DAYS right after). Maharashtra's
    sowing advisory uses the same 75-100 mm rule.
  * Pre-monsoon (irrigated) sowing is allowed only with evidence: the field
    was seen bare and then greened up before onset.
  * Cues combine through a robust likelihood (Gaussian + uniform outlier
    term), not a product with a 1e-6 floor, which turned fusion into a vote.
  * The answer carries P10-P90. Wider than INSUFFICIENT_SPAN_DAYS is reported
    as `insufficient_evidence`, never as a date.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from datetime import date, timedelta
from typing import Optional

import numpy as np

ONSET_MM = 75.0
DRY_SPELL_DAYS = 10
DRY_DAY_MM = 1.0
ONSET_SEARCH_FROM = (6, 1)       # month, day
ONSET_SEARCH_TO = (8, 15)
RAINFED_LAG_MAX = 21             # sowing within this many days after onset
IRRIGATED_EARLIEST = (4, 15)
CALENDAR_PAD_DAYS = 15
OUTLIER_P = 0.10
INSUFFICIENT_SPAN_DAYS = 25

# Days from sowing to the cue each sensor reports, and its spread.
OPTICAL_FIT_SIGMA = 7.0          # whole-curve fit: sowing is its own parameter
OPTICAL_SOS_LAG = {"Cotton": 24, "Soyabean": 18, "Tur": 26, "default": 21}
OPTICAL_SOS_SIGMA = 8.0
RADAR_LAG = {"Cotton": 32, "Soyabean": 24, "Tur": 34, "default": 28}
RADAR_SIGMA = 9.0


@dataclass
class Onset:
    date: Optional[date]
    cumulative_mm: float
    false_starts: list[date] = field(default_factory=list)
    note: str = ""


@dataclass(frozen=True)
class OnsetRule:
    """Rain-onset rule. Zone-specific: read from the Knowledge Library pack
    (calendar.onset_rule). DEFAULT_ONSET_RULE is Maharashtra's 75-100 mm
    sowing advisory, the pre-library behaviour everywhere."""

    search_from: tuple[int, int] = ONSET_SEARCH_FROM
    search_to: tuple[int, int] = ONSET_SEARCH_TO
    threshold_mm: float = ONSET_MM
    dry_spell_days: int = DRY_SPELL_DAYS
    dry_day_mm: float = DRY_DAY_MM
    rainfed_lag_max_days: int = RAINFED_LAG_MAX
    confirm_days: int = 20
    # Wet-spell criterion (0 = off): spell_mm within spell_days also starts the season.
    spell_mm: float = 0.0
    spell_days: int = 0
    # Prior weight kept on calendar days before onset (0 = hard cut-off).
    prior_floor: float = 0.0

    @classmethod
    def from_pack(cls, d: dict) -> "OnsetRule":
        return cls(tuple(d["search_from"]), tuple(d["search_to"]), float(d["threshold_mm"]),
                   int(d["dry_spell_days"]), float(d["dry_day_mm"]), int(d["rainfed_lag_max_days"]),
                   int(d.get("confirm_days", 20)), float(d.get("spell_mm", 0.0)),
                   int(d.get("spell_days", 0)), float(d.get("prior_floor", 0.0)))


DEFAULT_ONSET_RULE = OnsetRule()

# Location-independent agronomic onset (Sivakumar 1988): the first 3-day wet
# spell of 20 mm not followed by a dry spell longer than 7 days in the next
# 30. Defined for climates from arid to humid, so it is the rule wherever the
# Knowledge Library has no local one. Searched to 31 Aug for late-monsoon
# (arid) places. Being generic, it only softly shapes the sowing prior.
GENERIC_ONSET_RULE = OnsetRule(
    search_from=(6, 1), search_to=(8, 31), threshold_mm=0.0, dry_spell_days=8, dry_day_mm=1.0,
    rainfed_lag_max_days=RAINFED_LAG_MAX, confirm_days=30, spell_mm=20.0, spell_days=3,
    prior_floor=0.15,
)


def monsoon_onset(rain_by_day: dict[date, float], year: int, rule: Optional[OnsetRule] = None) -> Onset:
    """First day the rule's rain criterion is met (cumulative rain since the
    search start reaches `threshold_mm`, or a `spell_days` wet spell reaches
    `spell_mm`) with no dry spell of `dry_spell_days` in the `confirm_days` after it."""
    rule = rule or DEFAULT_ONSET_RULE
    d0 = d = date(year, *rule.search_from)
    end = date(year, *rule.search_to)
    if end < d0:                 # a search window that runs into the next year
        end = date(year + 1, *rule.search_to)
    cum = 0.0
    false_starts: list[date] = []
    use_spell = rule.spell_mm > 0 and rule.spell_days > 0
    spent = d0 - timedelta(days=1)   # rain up to this day was used by a false start
    while d <= end:
        cum += float(rain_by_day.get(d, 0.0) or 0.0)
        hit = rule.threshold_mm > 0 and cum >= rule.threshold_mm
        if not hit and use_spell:
            first = max(d - timedelta(days=rule.spell_days - 1), spent + timedelta(days=1))
            spell = sum(float(rain_by_day.get(first + timedelta(days=i), 0.0) or 0.0)
                        for i in range((d - first).days + 1))
            hit = spell >= rule.spell_mm
        if hit:
            run = longest = 0
            for k in range(1, rule.confirm_days + 1):
                r = rain_by_day.get(d + timedelta(days=k))
                if r is None:
                    continue
                run = run + 1 if r < rule.dry_day_mm else 0
                longest = max(longest, run)
            if longest < rule.dry_spell_days:
                if rule.threshold_mm > 0 and cum >= rule.threshold_mm:
                    note = f"{rule.threshold_mm:.0f} mm since {d0.day} {d0:%B} reached {d.isoformat()}"
                else:
                    note = (f"{rule.spell_mm:.0f} mm wet spell in {rule.spell_days} days ending "
                            f"{d.isoformat()}, no dry spell after it")
                return Onset(d, cum, false_starts, note)
            false_starts.append(d)
            cum = 0.0           # a false start resets the count
            spent = d
        d += timedelta(days=1)
    return Onset(None, cum, false_starts, f"onset not reached by {end.isoformat()}")


@dataclass
class SowingCue:
    family: str            # optical_fit | optical_sos | radar
    date: date
    sigma: float
    detail: str = ""


@dataclass
class SowingResult:
    status: str            # estimated | insufficient_evidence | no_cue
    date: Optional[date]
    p10: Optional[date]
    p90: Optional[date]
    sources: list[str]
    regime: str            # rainfed | irrigated_evidence
    onset: Optional[date]
    note: str

    def to_dict(self) -> dict:
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        return {"status": self.status, "date": iso(self.date), "p10": iso(self.p10),
                "p90": iso(self.p90), "sources": list(self.sources), "regime": self.regime,
                "onset": iso(self.onset), "note": self.note}


def _calendar_span(y: int, crop_sow_months: tuple[int, int]) -> tuple[date, date]:
    """First and last day of the sowing months starting in year y; a window
    whose last month is earlier than its first (Nov-Jan) ends in year y + 1."""
    m0, m1 = crop_sow_months
    end_year = y if m1 >= m0 else y + 1
    last = (date(end_year, m1 + 1, 1) if m1 < 12 else date(end_year + 1, 1, 1)) - timedelta(days=1)
    return date(y, m0, 1), last


def prior_weights(days: list[date], crop_sow_months: tuple[int, int], onset: Optional[date],
                  irrigated: bool, lag_max: int = RAINFED_LAG_MAX, floor: float = 0.0) -> np.ndarray:
    """Fixed prior over candidate sowing days. Never reshaped by a cue.

    `floor` > 0 keeps that weight on every calendar-window day the onset
    shape would push lower (before onset, long after it). Used with a generic
    onset rule: if the rule misplaces onset for this place, the satellite
    cues can still win instead of being forced weeks away."""
    y = days[0].year
    first, last = _calendar_span(y, crop_sow_months)
    cal_start = first - timedelta(days=CALENDAR_PAD_DAYS)
    cal_end = last + timedelta(days=CALENDAR_PAD_DAYS)
    w = np.zeros(len(days))
    for i, d in enumerate(days):
        if irrigated:
            if date(y, *IRRIGATED_EARLIEST) <= d <= cal_end:
                w[i] = 1.0
            continue
        if not cal_start <= d <= cal_end:
            continue
        if onset is None:
            w[i] = 1.0          # onset unknown: flat over the calendar window
            continue
        k = (d - onset).days
        if 0 <= k <= lag_max:
            # Triangular: most sowing in the first week after onset.
            w[i] = 1.0 - k / (lag_max + 1.0) * 0.7
        elif -7 <= k < 0:
            w[i] = 0.25          # a heavy shower in the week before onset
        elif k > lag_max:
            w[i] = 0.08          # sowing after a break in the monsoon: possible
        # Dates more than a week before onset stay at 0. A May green-up
        # (weeds, an orchard, a pre-monsoon cue) must not become the sowing date.
        if floor > 0:
            w[i] = max(w[i], floor)
    if w.sum() == 0:
        w[:] = 1.0
    return w / w.sum()


def posterior(days: list[date], prior: np.ndarray, cues: list[SowingCue]) -> np.ndarray:
    span = max(len(days), 1)
    k = np.arange(len(days))
    post = prior.copy()
    for c in cues:
        mu = (c.date - days[0]).days
        g = np.exp(-0.5 * ((k - mu) / c.sigma) ** 2) / (c.sigma * np.sqrt(2 * np.pi))
        post = post * ((1 - OUTLIER_P) * g + OUTLIER_P / span)
    s = post.sum()
    return post / s if s > 0 else prior


def _quantile(days: list[date], p: np.ndarray, q: float) -> date:
    c = np.cumsum(p)
    return days[min(int(np.searchsorted(c, q)), len(days) - 1)]


def estimate(
    crop: str,
    crop_sow_months: tuple[int, int],
    season_year: int,
    onset: Onset,
    cues: list[SowingCue],
    irrigated: bool = False,
    window_start: Optional[date] = None,
    axis: Optional[tuple[date, date]] = None,
    lag_max: int = RAINFED_LAG_MAX,
    prior_floor: float = 0.0,
) -> SowingResult:
    """`window_start` is the first day imagery was read for. A median before it
    is an extrapolation of a canopy already up on that day (sugarcane, an
    orchard, an early irrigated crop), not a measured sowing, so no date is
    printed for it.

    `axis` is the span of candidate sowing days: 1 Mar - 30 Sep of the season
    year by default (kharif); a rabi run passes one that crosses the new year."""
    y = season_year
    a0, a1 = axis or (date(y, 3, 1), date(y, 9, 30))
    days = [a0 + timedelta(days=i) for i in range((a1 - a0).days + 1)]
    prior = prior_weights(days, crop_sow_months, onset.date, irrigated, lag_max, prior_floor)
    regime = "irrigated_evidence" if irrigated else "rainfed"
    if not cues:
        return SowingResult("no_cue", None, None, None, [], regime, onset.date,
                            "No optical or radar cue for this field. Sowing was not invented.")
    post = posterior(days, prior, cues)
    p10, p50, p90 = (_quantile(days, post, q) for q in (0.10, 0.50, 0.90))
    used = [c.family for c in cues if abs((c.date - p50).days) <= 2.5 * c.sigma]
    if window_start is not None and p50 < window_start:
        return SowingResult("before_window", None, None, None, used, regime, onset.date,
                            f"Canopy already established on {window_start.isoformat()}, the first "
                            "day observed; sown before the season window, so no date is given.")
    span = (p90 - p10).days
    if span > INSUFFICIENT_SPAN_DAYS:
        return SowingResult("insufficient_evidence", None, p10, p90, used, regime, onset.date,
                            f"Sowing window {p10.isoformat()} to {p90.isoformat()} is wider than "
                            f"{INSUFFICIENT_SPAN_DAYS} days; reported as a window, not a date.")
    note = "Median of the onset prior times the optical and radar cues."
    rejected = [c.family for c in cues if c.family not in used]
    if rejected:
        note += f" Cue(s) {', '.join(rejected)} disagreed and were down-weighted as outliers."
    return SowingResult("estimated", p50, p10, p90, used, regime, onset.date, note)


SAR_REFERENCE_FILE = Path(__file__).resolve().parents[2] / "reference" / "sar_reference.json"
_SAR_DEFAULT = {"bare_vh_max_db": -20.0, "bare_cr_max_db": -8.5,
                "canopy_vh_min_db": -19.0, "canopy_cr_min_db": -9.0}


def load_sar_reference(path: Path = SAR_REFERENCE_FILE) -> dict:
    """Absolute Sentinel-1 bare-soil / canopy signatures (reference/sar_reference.json).

    Absolute, not relative to the field's own pre-season radar: a field may
    already carry a crop before the monsoon, and a baseline taken from it (or
    from its surroundings) would then call a crop "bare".
    """
    ref = dict(_SAR_DEFAULT)
    try:
        ref.update({k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items()
                    if k in _SAR_DEFAULT})
    except (OSError, ValueError):
        pass
    return ref


def radar_bare(vh_db: np.ndarray, cr_db: np.ndarray, ref: dict) -> np.ndarray:
    """True where a radar look shows bare soil (low VH and low cross-ratio).
    The cross-ratio barely moves when bare soil is wet (Marathwada June
    median -10.9 dB vs -10.4 dB dry), so monsoon rain does not read as a crop."""
    return (vh_db <= ref["bare_vh_max_db"]) & (cr_db <= ref["bare_cr_max_db"])


def radar_canopy(vh_db: np.ndarray, cr_db: np.ndarray, ref: dict) -> np.ndarray:
    return (vh_db >= ref["canopy_vh_min_db"]) & (cr_db >= ref["canopy_cr_min_db"])


def radar_emergence(dates: list[date], vh_db: np.ndarray, cr_db: np.ndarray,
                    ref: Optional[dict] = None) -> Optional[date]:
    """First of two consecutive canopy looks that FOLLOW a bare look.

    Uses the absolute signatures in `ref` (load_sar_reference): the field must
    first be seen bare by radar, then show a sustained canopy signature. A
    field already vegetated on 1 May returns None (no datable emergence).
    """
    ref = ref or load_sar_reference()
    vh = np.asarray(vh_db, float)
    cr = np.asarray(cr_db, float)
    ok = np.isfinite(vh) & np.isfinite(cr)
    looks = [(d, b, c) for d, b, c, k in zip(dates, radar_bare(vh, cr, ref), radar_canopy(vh, cr, ref), ok) if k]
    looks.sort(key=lambda t: t[0])
    seen_bare = False
    for (d1, b1, c1), (_, _, c2) in zip(looks, looks[1:]):
        if b1:
            seen_bare = True
            continue
        if seen_bare and c1 and c2:
            return d1
    return None


def radar_cue_sigma(gap_days: Optional[int]) -> float:
    """Spread of the radar cue for one field (S9).

    The canopy signature switched on somewhere between the last look before the
    first canopy look and that look itself. A gap of g days adds a uniform
    uncertainty of variance g^2 / 12 to the lag's own spread (RADAR_SIGMA).
    Sentinel-1 revisits each track every 12 days in 2026 (one look in ~6 days
    only where two tracks overlap), so the gap is not a constant."""
    g = max(float(gap_days or 0), 0.0)
    return float(np.sqrt(RADAR_SIGMA ** 2 + g * g / 12.0))


def radar_emergence_detail(dates: list[date], vh_db: np.ndarray, cr_db: np.ndarray,
                           ref: Optional[dict] = None, tracks: Optional[list[str]] = None) -> dict:
    """Radar evidence for one field: the merged emergence (radar_emergence), the
    look before it and the gap between them, and looks and emergence per orbit
    track. Tracks are reported, not voted: the cross-ratio cancels most of the
    incidence difference, and one track alone often has too few looks."""
    ref = ref or load_sar_reference()
    vh = np.asarray(vh_db, float)
    cr = np.asarray(cr_db, float)
    ok = np.isfinite(vh) & np.isfinite(cr)
    tracks = list(tracks) if tracks is not None else ["merged"] * len(dates)
    valid = sorted((d, t) for d, t, k in zip(dates, tracks, ok) if k)
    out: dict = {"looks": len(valid), "date": None, "previous_look": None, "gap_days": None,
                 "crossing": None, "median_revisit_days": None, "tracks": []}
    if len(valid) > 1:
        gaps = np.diff([d.toordinal() for d, _ in valid])
        out["median_revisit_days"] = float(np.median(gaps))
    emerg = radar_emergence(dates, vh, cr, ref)
    if emerg is not None:
        before = [d for d, _ in valid if d < emerg]
        out["date"] = emerg
        out["crossing"] = emerg
        if before:
            out["previous_look"] = before[-1]
            out["gap_days"] = (emerg - before[-1]).days
            # The canopy signature switched on somewhere in (previous look, first canopy look];
            # the lag (radar_lag) is to that switch, so the cue is dated at the interval's middle.
            out["crossing"] = emerg - timedelta(days=out["gap_days"] // 2)
    for t in sorted(set(tracks)):
        sel = [i for i, x in enumerate(tracks) if x == t]
        n_ok = int(ok[sel].sum()) if sel else 0
        e = radar_emergence([dates[i] for i in sel], vh[sel], cr[sel], ref) if n_ok >= 3 else None
        out["tracks"].append({"track": t, "looks": n_ok, "emergence": e})
    return out


# NDVI at which the radar canopy signature switches on: 50 % of looks at
# NDVI 0.35-0.40 on labelled Marathwada parcels (radar look paired with an
# optical look in the same 10-day bin, n ~ 18,000).
RADAR_CANOPY_NDVI = 0.37


def radar_lag(curve) -> int:
    """Days from sowing to the radar canopy signature for one crop: the first
    DAS at which its reference NDVI curve reaches RADAR_CANOPY_NDVI. Ties the
    radar cue to the same curves the optical fit uses, instead of constants."""
    if curve is None:
        return RADAR_LAG["default"]
    das = np.arange(0, 200)
    v = curve.value(das)
    hit = np.nonzero(v >= RADAR_CANOPY_NDVI)[0]
    return int(das[hit[0]]) if len(hit) else RADAR_LAG["default"]


def lag_for(table: dict[str, int], crop: str) -> int:
    return table.get(crop, table["default"])
