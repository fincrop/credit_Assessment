"""The raster engine's view of the Knowledge Library (WP1.7).

Everything the engine used to read from module constants -- sowing months,
reference curves, stage bands, crop groups, sowing-cue lags, harvest rules,
the data window start -- now comes from ``fi_core.knowledge``.

Where a run is, three cases:

  * a ``location`` (state / district / taluka) or a ``zone_id``: the library's
    fallback chain answers (national -> state -> zone -> taluka). A place with
    no pack of its own gets national crop knowledge plus generic, data-driven
    rules (agronomic onset, curves from season length, generic risk rules).
    Nothing region-specific is required for a sensible answer;
  * neither (legacy callers): LEGACY_DEFAULT_ZONE (Marathwada), which
    reproduces the old constants exactly (tests/test_knowledge_parity.py and
    the WP1.7 golden comparison).

Fallbacks below are the old hard-coded defaults, used only for crops the
library does not know (e.g. "Unknown").
"""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from fi_core.knowledge import LEGACY_DEFAULT_ZONE, ResolvedPack, default_library

from src.raster import reference as rf
from src.raster import sowing as sw

# Old engine defaults, kept for crops outside the library.
_FALLBACK_SOW = {"kharif": (6, 7)}
_FALLBACK_SOW_OTHER = (10, 12)
_FALLBACK_MONITOR_START = {"kharif": (5, 1), "rabi": (9, 15)}
_FALLBACK_OPTICAL_SOS_LAG = 21
# engine._fit_bounds before the library: kharif search 1 Jun - 15 Aug (1 May if
# irrigated; with onset from max(25 May, onset - 7)); every other season 15 Sep - 31 Dec.
_FALLBACK_SEARCH = {
    "kharif": {"search_from": [6, 1], "search_to": [8, 15], "irrigated_from": [5, 1],
               "onset_floor": [5, 25], "onset_lead_days": 7, "peak_search_from": [6, 1]},
}
# Span of candidate sowing days per season (engine-level, not crop knowledge).
_SOWING_AXIS = {
    "kharif": ((3, 1), (9, 30)),
    "late_kharif": ((5, 1), (12, 31)),
    "rabi": ((8, 1), (4, 30)),        # crosses the new year
    "zaid": ((12, 1), (6, 30)),
    "summer": ((12, 1), (6, 30)),
}

# Stage names by tau (= DAS / season length) for a crop whose pack gives no stage bands
# in this season (e.g. wheat in a kharif run, or a crop outside the library). These are
# the point engine's old tables (src/library.py), moved here unchanged in P1 so the raster
# engine no longer imports the point engine; stage output is identical.
_STAGES_DEFAULT = ((0.00, 0.12, "emergence"), (0.12, 0.40, "vegetative"), (0.40, 0.70, "reproductive"),
                   (0.70, 0.88, "fill"), (0.88, 1.01, "maturity"))
_STAGES_CEREAL = ((0.00, 0.12, "establishment"), (0.12, 0.38, "tillering"), (0.38, 0.58, "heading"),
                  (0.58, 0.82, "grain fill"), (0.82, 1.01, "maturity"))
_STAGES_COTTON = ((0.00, 0.10, "emergence"), (0.10, 0.32, "vegetative"), (0.32, 0.55, "flowering"),
                  (0.55, 0.82, "boll"), (0.82, 1.01, "maturity"))
_STAGES_LEGUME = ((0.00, 0.12, "emergence"), (0.12, 0.38, "vegetative"), (0.38, 0.58, "flowering"),
                  (0.58, 0.85, "pod fill"), (0.85, 1.01, "maturity"))
_STAGES_TUBER = ((0.00, 0.12, "emergence"), (0.12, 0.35, "vegetative"), (0.35, 0.78, "bulking"),
                 (0.78, 1.01, "maturity"))
_STAGES_CANE = ((0.00, 0.15, "establishment"), (0.15, 0.70, "grand growth"), (0.70, 1.01, "ripening"))
_FALLBACK_STAGES = {
    "Wheat": _STAGES_CEREAL, "Rice": _STAGES_CEREAL, "Bajra": _STAGES_CEREAL, "Jowar": _STAGES_CEREAL,
    "Maize": _STAGES_DEFAULT,
    "Soyabean": _STAGES_LEGUME, "Groundnut": _STAGES_LEGUME, "Gram": _STAGES_LEGUME, "Tur": _STAGES_LEGUME,
    "Cotton": _STAGES_COTTON,
    "Potato": _STAGES_TUBER, "Onion": _STAGES_TUBER,
    "Banana": _STAGES_CANE, "Sugarcane": _STAGES_CANE,
}


def fallback_stage(crop: str, tau: float) -> str:
    """Stage name from the old per-crop tau tables; any other crop uses the default table."""
    if tau <= 0:
        return "pre-emergence"
    bands = _FALLBACK_STAGES.get(crop, _STAGES_DEFAULT)
    for lo, hi, name in bands:
        if lo <= tau < hi:
            return name
    return bands[-1][2]


# Generic reference-curve shape, as fractions of season length L: the median of
# the seven annual parametric curves in reference.DEFAULT_CURVES (their spread
# is small: t_rise 0.21-0.26 L, t_fall 0.77-0.81 L). The curve fit stretches
# 0.85-1.15x and solves amplitude in closed form, so a season length within
# ~15 % is enough for a usable sowing fit and stage.
_SHAPE = {"t_rise": 0.231, "k_rise": 16.9, "t_fall": 0.778, "k_fall": 13.5}
DERIVED_CURVE_SOURCE = "derived_from_season_length"
# zone_id meaning "location unknown, use national knowledge only" (not legacy Marathwada).
NATIONAL = "national"


def derived_curve(crop: str, season_days: int, cover_max: Optional[float] = None) -> rf.CropCurve:
    """Double-logistic reference for a crop with no curve, from its season length."""
    L = float(season_days)
    cover = 0.85 if cover_max is None else float(cover_max)
    peak = min(0.82, max(0.45, 0.25 + 0.55 * cover))
    return rf.CropCurve(crop=crop, t_rise=_SHAPE["t_rise"] * L, k_rise=_SHAPE["k_rise"] / L,
                        t_fall=_SHAPE["t_fall"] * L, k_fall=_SHAPE["k_fall"] / L,
                        base=0.18, peak=round(peak, 3), source=DERIVED_CURVE_SOURCE)


def _has_location(location: Optional[dict]) -> bool:
    return bool(location) and any(str(location.get(k) or "").strip() for k in ("state", "district", "taluka"))


@dataclass
class EngineKnowledge:
    season: str
    zone_id: Optional[str] = None
    location: Optional[dict] = None          # {"state", "district", "taluka"}; any may be missing
    _cache: dict = field(default_factory=dict, repr=False)

    def __post_init__(self):
        self.library = default_library()
        national = self.zone_id == NATIONAL
        if national:
            self.zone_id = None
        self.legacy = not national and not self.zone_id and not _has_location(self.location)
        if self.legacy:
            self.zone_id = LEGACY_DEFAULT_ZONE
        loc = {} if national else (self.location or {})
        self._where = ({"zone_id": self.zone_id} if self.zone_id else
                       {k: (str(loc.get(k)).strip() or None) if loc.get(k) else None
                        for k in ("state", "district", "taluka")})
        place = self.library.zones.locate(**self._where)
        self.zone_id = place.zone_id
        self.matched_by = "legacy_default" if self.legacy else place.matched_by
        self.state = place.state

    # ------------------------------------------------------------------ core
    def pack(self, crop: str, season: Optional[str] = None) -> Optional[ResolvedPack]:
        """Resolved pack for crop in this zone, or None when the library has no answer.

        Tries the requested season, then late_kharif for a kharif request (a
        late-kharif crop is still kharif-sown), then perennial, then any other
        season the crop has -- crop-wide blocks (curves, stage bands, groups)
        must not vanish because a crop is out of season; season-bound reads
        (sowing months, data window) check ``rp.season`` themselves.
        """
        season = season or self.season
        key = (crop, season)
        if key not in self._cache:
            found = None
            tries = [season] + (["late_kharif"] if season == "kharif" else []) + ["perennial"]
            tries += sorted({s for p in self.library.packs if p.crop == crop for s in p.seasons} - set(tries))
            for s in tries:
                rp = self.library.resolve(crop, season=s, **self._where)
                if rp.crop and rp.readiness_reason not in (
                        "unknown_crop", "crop_not_in_library", "season_not_in_library"):
                    found = rp
                    break
            self._cache[key] = found
        return self._cache[key]

    def _block(self, crop: str, name: str, season: Optional[str] = None) -> Optional[dict]:
        rp = self.pack(crop, season)
        return rp.block(name) if rp else None

    # ------------------------------------------------------------------ engine reads
    def sow_months(self, crop: str, season: Optional[str] = None) -> tuple[int, int]:
        season = season or self.season
        rp = self.pack(crop, season)
        if rp is not None and rp.season in (season, "late_kharif"):
            cal = rp.block("calendar") or {}
            if cal.get("sow_months"):
                return tuple(cal["sow_months"])
        return _FALLBACK_SOW.get(season, _FALLBACK_SOW_OTHER)

    def curves(self, run_crops=()) -> dict[str, rf.CropCurve]:
        """Reference curves: the library's, plus -- for crops in this run that
        have none -- one derived from the pack's season length (Castor, Cumin,
        Wheat, Gram ...). Derived curves are only built for crops in season, and
        never in a legacy run (parity)."""
        out: dict[str, rf.CropCurve] = {}
        for crop in self.library.crops():
            blk = self._block(crop, "curves")
            if not blk or "ndvi" not in blk:
                continue
            c = blk["ndvi"]
            out[crop] = rf.CropCurve(
                crop=crop, t_rise=c["t_rise"], k_rise=c["k_rise"], t_fall=c["t_fall"],
                k_fall=c["k_fall"], base=c["base"], peak=c["peak"], source=c["curve_source"],
                perennial=c.get("perennial", False), n_fields=c.get("n_fields", 0))
        if self.legacy:
            return out
        same = {self.season} | ({"late_kharif"} if self.season == "kharif" else set())
        for crop in sorted(set(run_crops) - set(out)):
            rp = self.pack(crop)
            if rp is None or rp.season not in same:
                continue
            days = (rp.block("calendar") or {}).get("season_days")
            if days:
                out[crop] = derived_curve(crop, days[1], (rp.block("physiology") or {}).get("cover_max"))
        return out

    def group_names(self, fields, groups: dict[str, tuple[str, ...]]) -> Optional[dict[str, str]]:
        """Which crop an unnamed field of a decided group is called, from the
        village's own declared crops: the group's crop that most declared fields
        carry, if at least half of them do. Legacy runs keep the Marathwada
        names (None = reference module default)."""
        if self.legacy:
            return None
        group_of = {c: g for g, cs in groups.items() for c in cs}
        votes: dict[str, Counter] = {}
        for f in fields:
            crop = str(f.get("crop") or "")
            if crop in group_of:
                votes.setdefault(group_of[crop], Counter())[crop] += 1
        out = {}
        for g, cnt in votes.items():
            crop, n = cnt.most_common(1)[0]
            if n >= 3 and n / sum(cnt.values()) >= 0.5:
                out[g] = crop
        return out

    def risk_rules(self, crop: str) -> list[dict]:
        """Crop risk rules for this place, plus generic rules for kinds the crop lacks."""
        from fi_core import risk

        rp = self.pack(crop)
        return risk.rules_for(rp.risk_rules if rp is not None else ())

    def groups(self, crops) -> dict[str, tuple[str, ...]]:
        """In-season crop groups for this zone and season, over the given crops.

        Only this season's groups: a rabi field is never sorted into kharif
        groups. Perennial cane sits in the kharif long-season group (a fresh
        planting rises like cotton), so perennials join kharif runs only.
        """
        same = {self.season} | ({"late_kharif", "perennial"} if self.season == "kharif" else set())
        out: dict[str, list[str]] = {}
        for crop in crops:
            rp = self.pack(crop)
            if rp is None or rp.season not in same:
                continue
            blk = rp.block("grouping")
            if blk and blk.get("group"):
                out.setdefault(blk["group"], []).append(crop)
        return {g: tuple(c) for g, c in out.items()}

    def stage_bands(self, crop: str) -> Optional[tuple]:
        blk = self._block(crop, "stages")
        if not blk or not blk.get("bands"):
            return None
        return tuple((float(lo), float(hi), name) for lo, hi, name in blk["bands"])

    def season_length(self, crop: str) -> Optional[float]:
        """The crop's typical season length in days (pack calendar median), used to place
        stages and the harvest. None in a legacy run (parity: the curve's own length) or
        when the pack has no calendar length."""
        if self.legacy:
            return None
        days = (self._block(crop, "calendar") or {}).get("season_days")
        return float(days[1]) if days and len(days) >= 2 else None

    def stage_das_bands(self, crop: str) -> Optional[tuple]:
        """Agronomic stages by days after sowing ((lo, hi, name), ...), or None."""
        blk = self._block(crop, "stages")
        if not blk or not blk.get("das_bands"):
            return None
        return tuple((float(lo), float(hi), name) for lo, hi, name in blk["das_bands"])

    def stage_clock(self, crop: str) -> str:
        """"gdd" only when the pack says so and gives GDD bands; otherwise "das" (S6)."""
        blk = self._block(crop, "stages") or {}
        return "gdd" if blk.get("clock") == "gdd" and blk.get("gdd_bands") else "das"

    def gdd_bands(self, crop: str) -> Optional[tuple]:
        blk = self._block(crop, "stages")
        if not blk or not blk.get("gdd_bands"):
            return None
        return tuple((float(lo), float(hi), name) for lo, hi, name in blk["gdd_bands"])

    def base_temp(self, crop: str) -> Optional[float]:
        """The crop's base temperature for growing degree days (stages.base_temp_c), or None."""
        v = (self._block(crop, "stages") or {}).get("base_temp_c")
        return float(v) if v is not None else None

    def check_until_das(self, crop: str) -> Optional[int]:
        """The phenology crop check looks only this far into the season (multi-pick crops)."""
        blk = self._block(crop, "stages") or {}
        v = blk.get("check_until_das")
        return int(v) if v else None

    def optical_sos_lag(self, crop: str) -> int:
        blk = self._block(crop, "stages") or {}
        return int(blk.get("optical_sos_lag_days", _FALLBACK_OPTICAL_SOS_LAG))

    def harvest_rule(self, crop: str) -> Optional[dict]:
        return self._block(crop, "harvest")

    def monitor_start(self, crops) -> tuple[int, int]:
        """Earliest data-window start any crop in the run needs for this season."""
        starts = []
        for crop in crops:
            rp = self.pack(crop)
            if rp is not None and rp.season == self.season:
                ms = (rp.block("calendar") or {}).get("monitor_start")
                if ms:
                    starts.append(tuple(ms))
        if starts:
            return min(starts)
        return _FALLBACK_MONITOR_START.get(self.season, (5, 1))

    # ------------------------------------------------------------------ season-level reads
    def _season_calendars(self, crops):
        for crop in crops:
            rp = self.pack(crop)
            if rp is not None and rp.season == self.season:
                yield rp.block("calendar") or {}

    def onset(self, crops) -> tuple[sw.OnsetRule, bool, str]:
        """(rule, anchored, source) for this village and season.

        Anchored when any crop's pack says rainfed sowing follows onset this
        season. The rule is the zone's own (most common among the run's crops);
        without one the pre-library Maharashtra rule is used and reported as
        `default_not_zone_specific`.
        """
        cals = list(self._season_calendars(crops))
        anchored = any(c.get("onset_anchor") for c in cals)
        rules = [json.dumps(c["onset_rule"], sort_keys=True) for c in cals if c.get("onset_rule")]
        if rules:
            best = Counter(rules).most_common(1)[0][0]
            return sw.OnsetRule.from_pack(json.loads(best)), anchored, f"zone:{self.zone_id}"
        if self.legacy:
            return sw.DEFAULT_ONSET_RULE, anchored, "default_not_zone_specific"
        # No local rule: the location-independent agronomic onset, softly applied.
        return sw.GENERIC_ONSET_RULE, anchored, "generic:agronomic_onset"

    def _search(self, crop: Optional[str]) -> Optional[dict]:
        rp = self.pack(crop) if crop else None
        if rp is not None and rp.season == self.season:
            s = (rp.block("calendar") or {}).get("sowing_search")
            if s:
                return s
        for cal in self._season_calendars(self.library.crops()):
            if cal.get("sowing_search"):
                return cal["sowing_search"]
        return _FALLBACK_SEARCH.get(self.season)

    def fit_bounds(self, crop: Optional[str], year: int, onset: Optional[date],
                   irrigated: bool) -> tuple[date, date]:
        """Days the curve fit may call sowing (engine._fit_bounds, from the pack)."""
        s = self._search(crop)
        if s is None:
            return date(year, 9, 15), date(year, 12, 31)
        lo = date(year, *s["irrigated_from"]) if irrigated else date(year, *s["search_from"])
        if not irrigated and onset is not None and s.get("onset_floor"):
            lo = max(date(year, *s["onset_floor"]), onset - timedelta(days=int(s.get("onset_lead_days") or 0)))
        hi = date(year, *s["search_to"])
        if hi < date(year, *s["search_from"]):
            hi = date(year + 1, *s["search_to"])
        return lo, hi

    def peak_search_start(self, crops, year: int) -> date:
        s = None
        for cal in self._season_calendars(crops):
            if cal.get("sowing_search"):
                s = cal["sowing_search"]
                break
        s = s or self._search(None)
        return date(year, *s["peak_search_from"]) if s else date(year, 6, 1)

    def sowing_axis(self, year: int) -> tuple[date, date]:
        """Candidate sowing days for the season (kharif: 1 Mar - 30 Sep, as before)."""
        a0, a1 = _SOWING_AXIS.get(self.season, _SOWING_AXIS["kharif"])
        start = date(year, *a0)
        end = date(year, *a1)
        return start, end if end > start else date(year + 1, *a1)

    def _field_scope(self, rp: ResolvedPack, block: str, name: str) -> Optional[str]:
        """The most specific pack ("level:scope_id") that sets ``block.name`` in this resolution."""
        by_key = {p.key: p for p in self.library.packs}
        for key in reversed(rp.scopes_used):
            p = by_key.get(key)
            if p is None:
                continue
            for blocks in (p.seasons.get(rp.season), p.common):
                blk = getattr(blocks, block, None) if blocks is not None else None
                if blk is not None and getattr(blk, name, None) is not None:
                    return f"{p.level}:{p.scope_id}"
        return None

    def yield_window(self, crop: str) -> tuple[tuple[int, int], str]:
        """(DAS span whose canopy most decides yield, where it came from).

        The pack's ``yield_prior.reproductive_das``; a crop without one uses the
        generic window (yield_index.DEFAULT_WINDOW)."""
        from src.raster import yield_index as yi

        rp = self.pack(crop)
        das = ((rp.block("yield_prior") or {}).get("reproductive_das")) if rp else None
        if das and len(das) == 2:
            return (int(das[0]), int(das[1])), f"pack:{self._field_scope(rp, 'yield_prior', 'reproductive_das')}"
        return yi.DEFAULT_WINDOW, "generic_default"

    def radiation_use(self, crop: str) -> Optional[dict]:
        """RUE, harvest index and harvested product for the radiation-use yield line (S7):
        the pack's physiology block, or None when the crop has no RUE or harvest index."""
        rp = self.pack(crop)
        phy = (rp.block("physiology") or {}) if rp else {}
        if not phy.get("rue") or not phy.get("harvest_index"):
            return None
        return {"rue": float(phy["rue"]), "harvest_index": float(phy["harvest_index"]),
                "product": phy.get("harvest_product"), "status": phy.get("status"),
                "scope": self._field_scope(rp, "physiology", "rue")}

    def water_balance(self) -> dict:
        """Village bucket parameters for this run's place (fi_knowledge site/water_balance.yaml)."""
        from fi_core.knowledge import water_balance

        return water_balance(state=self.state, zone_id=self.zone_id)

    def provenance(self, crops) -> dict:
        """What the run knew, per crop: readiness, pack version, scopes, yield window; and
        the village water-bucket parameters."""
        per_crop = {}
        for crop in sorted(set(crops)):
            rp = self.pack(crop)
            per_crop[crop] = ({"readiness": rp.readiness, "readiness_reason": rp.readiness_reason,
                               "season": rp.season, "pack_version": rp.version,
                               "scopes": list(rp.scopes_used)}
                              if rp else {"readiness": "L0", "readiness_reason": "not_in_library"})
            window, source = self.yield_window(crop)
            per_crop[crop]["yield_window"] = {"das": list(window), "source": source}
            per_crop[crop]["stage_clock"] = self.stage_clock(crop)
            per_crop[crop]["base_temp_c"] = self.base_temp(crop)
        return {"zone_id": self.zone_id, "matched_by": self.matched_by, "state": self.state,
                "season": self.season, "crops": per_crop, "water_balance": self.water_balance()}


def pick_schedule(rule: Optional[dict], sow: date, stretch: float, as_of: date) -> list[dict]:
    """Expected picking events of a multi-pick crop: first pick, then every ``pick_interval_days``.

    Picks are expected dates from the crop's own timing (scaled by the field's
    fitted stretch) inside the harvest window; 10 m imagery cannot see a pick, so
    each carries ``status``: ``done`` (expected before the run date), ``due``
    (within a week of it) or ``upcoming``.
    """
    if not rule or rule.get("kind") != "multi_pick":
        return []
    window = harvest_window(rule, sow, stretch, None)
    start, end = date.fromisoformat(window["start"]), date.fromisoformat(window["end"])
    interval = max(7, int(round(int(rule.get("pick_interval_days") or 25) * stretch)))
    n_max = int(rule.get("max_picks") or 4)
    picks = []
    day = start
    while day <= end and len(picks) < n_max:
        gap = (as_of - day).days
        status = "done" if gap > 7 else ("due" if gap >= -7 else "upcoming")
        picks.append({"pick": len(picks) + 1, "expected": day.isoformat(), "status": status})
        day = day + timedelta(days=interval)
    return picks


def harvest_window(rule: Optional[dict], sow: date, stretch: float, curve: rf.CropCurve,
                   season_length: Optional[float] = None) -> dict:
    """Harvest window from the pack's harvest rule (engine._harvest_window logic).

    A single-harvest crop is harvested at the end of its typical season
    (``season_length``: the pack calendar's median) times the field's stretch. Without
    one (legacy runs) the reference curve's own length is used, which for the
    hand-set parametric curves is the canopy ~95% gone -- weeks after a groundnut
    or maize harvest.
    """
    if rule and rule.get("kind") == "multi_pick":
        start = sow + timedelta(days=int(rule["first_pick_das"] * stretch))
        end = sow + timedelta(days=int(rule["last_pick_das"] * stretch))
        earliest = tuple(rule.get("earliest_month_day") or ())
        if earliest:
            start = max(start, date(sow.year, *earliest))
        if rule.get("latest_month_day"):
            latest = tuple(rule["latest_month_day"])
            # A cut-off earlier in the calendar than the first pick (31 Jan after
            # 1 Oct) falls in the next year; a later one (31 Dec) in the same year.
            same_year = bool(earliest) and latest > earliest
            end = min(end, date(sow.year if same_year else sow.year + 1, *latest))
        return {"kind": "multi_pick", "start": start.isoformat(), "end": end.isoformat()}
    half = int((rule or {}).get("window_half_days", 12))
    end_das = (season_length or curve.season_days) * stretch
    return {"kind": "single", "start": (sow + timedelta(days=int(end_das - half))).isoformat(),
            "end": (sow + timedelta(days=int(end_das + half))).isoformat()}
