"""Knowledge pack schema.

A pack file holds what one scope (national, a state, a NARP zone, ...) knows
about one crop. Crop-wide blocks sit under ``common``; per-season blocks under
``seasons.<name>`` override them. Every block carries its own ``source`` and
``status`` so each number can be traced and graded.

Unknown keys are rejected everywhere: a typo in a pack must fail the load, not
silently fall back to a parent value.
"""
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 1


class Status(str, Enum):
    """How far a value can be trusted. Ordered weakest to strongest."""

    template = "template"      # generic crop-type default, not crop- or place-specific
    draft = "draft"            # sourced but not yet reviewed by an agronomist
    reviewed = "reviewed"      # agronomist-accepted literature value
    calibrated = "calibrated"  # fitted on our own labels for this scope

    @property
    def rank(self) -> int:
        return _STATUS_RANK[self]


_STATUS_RANK = {Status.template: 0, Status.draft: 1, Status.reviewed: 2, Status.calibrated: 3}

Level = Literal["template", "national", "region", "state", "zone", "taluka"]
LEVEL_RANK = {"template": 0, "national": 1, "region": 2, "state": 3, "zone": 4, "taluka": 5}

Season = Literal["kharif", "late_kharif", "rabi", "zaid", "summer", "perennial"]


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str = Field(min_length=1)
    status: Status
    note: Optional[str] = None


MonthPair = tuple[int, int]


def _check_month_pair(v: MonthPair) -> MonthPair:
    a, b = v
    if not (1 <= a <= 12 and 1 <= b <= 12):
        raise ValueError(f"months must be 1..12, got {v}")
    return v


class OnsetRule(BaseModel):
    """Rain onset. Two criteria, either may fire: cumulative rain since
    ``search_from`` reaches ``threshold_mm`` (0 = off), or a wet spell of
    ``spell_mm`` within ``spell_days`` (0 = off). Either is then confirmed by
    no dry spell of ``dry_spell_days`` within ``confirm_days``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    search_from: tuple[int, int]          # (month, day)
    search_to: tuple[int, int]
    threshold_mm: float = Field(ge=0)
    dry_spell_days: int = Field(gt=0)
    dry_day_mm: float = Field(ge=0)
    rainfed_lag_max_days: int = Field(gt=0)
    confirm_days: int = Field(default=20, gt=0)          # days after onset checked for a dry spell
    spell_mm: float = Field(default=0.0, ge=0)
    spell_days: int = Field(default=0, ge=0)
    # Sowing-prior weight kept on calendar days the onset rule would rule out.
    # 0 = hard (a locally reviewed rule); > 0 = soft, for generic rules, so a
    # misplaced onset cannot push sowing far from what the satellite saw.
    prior_floor: float = Field(default=0.0, ge=0, lt=1)

    @model_validator(mode="after")
    def _one_criterion(self):
        if self.threshold_mm <= 0 and not (self.spell_mm > 0 and self.spell_days > 0):
            raise ValueError("onset rule needs threshold_mm > 0 or spell_mm and spell_days > 0")
        return self


MonthDay = tuple[int, int]


class SowingSearch(BaseModel):
    """Days the curve fit may call sowing. A `to` earlier in the year than `from`
    wraps into the next year (rabi)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    search_from: MonthDay                 # rainfed fit window start
    search_to: MonthDay
    irrigated_from: MonthDay              # irrigated fit window start (needs radar evidence)
    onset_floor: Optional[MonthDay] = None    # with onset: start = max(floor, onset - lead)
    onset_lead_days: Optional[int] = None
    peak_search_from: MonthDay            # phenology looks for the season peak from here


class Calendar(_Block):
    sow_months: Optional[MonthPair] = None
    peak_months: Optional[MonthPair] = None
    season_days: Optional[tuple[int, int, int]] = None   # min, typical, max
    onset_anchor: Optional[bool] = None                   # rainfed sowing follows monsoon onset
    onset_rule: Optional[OnsetRule] = None
    monitor_start: Optional[tuple[int, int]] = None       # (month, day) data window start
    sowing_search: Optional[SowingSearch] = None
    # Seedling age at transplanting (nursery days). A farmer's date for a transplanted
    # crop is the transplanting date; the crop's clock started this many days earlier.
    transplant_age_days: Optional[int] = None

    @field_validator("transplant_age_days")
    @classmethod
    def _age(cls, v):
        if v is not None and not 0 <= v <= 60:
            raise ValueError(f"transplant_age_days must be 0-60, got {v}")
        return v

    @field_validator("sow_months", "peak_months")
    @classmethod
    def _months(cls, v):
        return None if v is None else _check_month_pair(v)

    @field_validator("season_days")
    @classmethod
    def _ordered(cls, v):
        if v is not None and not (0 < v[0] <= v[1] <= v[2]):
            raise ValueError(f"season_days must be 0 < min <= typical <= max, got {v}")
        return v


StageBand = tuple[float, float, str]


class Stages(_Block):
    bands: Optional[tuple[StageBand, ...]] = None          # (tau_lo, tau_hi, name), tau = DAS / season
    # Agronomic stages by days after sowing (lo_das, hi_das, name), scaled by the field's
    # fitted timing stretch. Preferred over ``bands`` when present: crop stages follow
    # the crop's own clock, not the NDVI curve's season length.
    das_bands: Optional[tuple[StageBand, ...]] = None
    # The phenology crop check compares curves only up to this DAS. For a multi-pick
    # crop the canopy after boll opening varies with rain and picking (rainfed cotton
    # senesces early); it does not tell crops apart.
    check_until_das: Optional[int] = None
    base_temp_c: Optional[float] = None
    opt_temp_c: Optional[float] = None
    ceiling_temp_c: Optional[float] = None
    heat_tmax_c: Optional[float] = None
    emergence_ndvi: Optional[float] = None
    emergence_lag_days: Optional[int] = None
    tau_peak: Optional[float] = None
    optical_sos_lag_days: Optional[int] = None             # sowing -> optical start of season
    radar_lag_days: Optional[int] = None                   # sowing -> radar emergence
    # Stage clock (S6). "das" (default): stages follow das_bands / bands. "gdd": stages follow
    # growing degree days since sowing ((Tmax + Tmin) / 2 - base_temp_c, floored at 0) through
    # gdd_bands (lo_gdd, hi_gdd, name). Only switch a crop to "gdd" with cited bands.
    clock: Optional[Literal["das", "gdd"]] = None
    gdd_bands: Optional[tuple[StageBand, ...]] = None

    @field_validator("bands", "das_bands")
    @classmethod
    def _contiguous(cls, v):
        if v is None:
            return v
        if not v:
            raise ValueError("bands must not be empty")
        if v[0][0] != 0.0:
            raise ValueError("first stage band must start at 0")
        for (lo, hi, _), (lo2, _, _) in zip(v, v[1:]):
            if hi != lo2:
                raise ValueError(f"stage bands must be contiguous, gap at {hi} -> {lo2}")
        for lo, hi, name in v:
            if not (lo < hi) or not name:
                raise ValueError(f"bad stage band {(lo, hi, name)}")
        return v


class Curve(BaseModel):
    """Double-logistic reference, parameters as raster.reference.CropCurve."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    t_rise: float
    k_rise: float = Field(gt=0)
    t_fall: float
    k_fall: float = Field(gt=0)
    base: float
    peak: float
    perennial: bool = False
    n_fields: int = 0
    curve_source: str                                      # e.g. parametric_default, labelled_mh2023


class Curves(_Block):
    ndvi: Optional[Curve] = None


class Harvest(_Block):
    kind: Literal["single", "multi_pick"]
    first_pick_das: Optional[int] = None
    last_pick_das: Optional[int] = None
    earliest_month_day: Optional[tuple[int, int]] = None   # clip: not before this date in the sowing year
    latest_month_day: Optional[tuple[int, int]] = None     # clip: not after this date in the next year
    window_half_days: Optional[int] = None                 # single: end of season +/- this
    pick_interval_days: Optional[int] = None               # multi_pick: days between successive picks
    max_picks: Optional[int] = None                        # multi_pick: expected number of picks

    @model_validator(mode="after")
    def _shape(self):
        if self.kind == "multi_pick" and (self.first_pick_das is None or self.last_pick_das is None):
            raise ValueError("multi_pick harvest needs first_pick_das and last_pick_das")
        return self


class Physiology(_Block):
    rue: Optional[float] = None                            # g dry matter per MJ intercepted PAR
    harvest_index: Optional[float] = None                  # harvested product / above-ground dry matter
    harvest_product: Optional[str] = None                  # what the index refers to (lint, pods, grain)
    cover_max: Optional[float] = None
    residue_cover: Optional[float] = None
    rainfed_kharif: Optional[bool] = None
    perennial: Optional[bool] = None


class Grouping(_Block):
    group: str                                             # in-season crop group, e.g. long_season_kharif


class YieldPrior(_Block):
    default_t_ha: Optional[float] = None                   # order-of-magnitude fallback only
    district_table: Optional[str] = None                   # e.g. evaluation/reference/district_yields.csv
    reproductive_das: Optional[tuple[int, int]] = None     # DAS span whose canopy most decides yield


class DayCondition(BaseModel):
    """Weather a day must show for a risk rule to count it. Every bound given
    must hold; RH is the daily mean, derived from ERA5 VPD and mean temperature."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tmax_min: Optional[float] = None
    tmax_max: Optional[float] = None
    tmin_min: Optional[float] = None
    tmin_max: Optional[float] = None
    tmean_min: Optional[float] = None
    tmean_max: Optional[float] = None
    rh_min: Optional[float] = Field(default=None, ge=0, le=100)
    rh_max: Optional[float] = Field(default=None, ge=0, le=100)
    rain_min_mm: Optional[float] = Field(default=None, ge=0)
    rain_max_mm: Optional[float] = Field(default=None, ge=0)


class RiskRule(_Block):
    """Stage x weather window in which a pest or disease is favoured.

    A risk window, never a detection: the satellite does not see the pest.
    The rule fires when ``min_run_days`` consecutive days meet ``day`` while
    the crop is in one of ``stages`` (or inside ``das``); ``high_run_days``
    consecutive days raise the severity from moderate to high.
    """

    id: str = Field(min_length=1)
    # Pest / disease: weather favours the agent. Heat / cold: weather at a sensitive stage
    # (S5). All are risk windows, never detections or observed damage.
    kind: Literal["pest_risk_window", "disease_risk_window", "heat_stress_window", "cold_stress_window"]
    agent: str = Field(min_length=1)                       # what is favoured, e.g. "whitefly"
    stages: Optional[tuple[str, ...]] = None               # stage names from the crop's bands
    das: Optional[tuple[int, int]] = None                  # or a days-after-sowing span
    day: DayCondition
    min_run_days: int = Field(default=3, ge=1)
    high_run_days: Optional[int] = Field(default=None, ge=1)
    expires_days: int = Field(default=5, ge=1)

    @model_validator(mode="after")
    def _scoped(self):
        if not self.stages and not self.das:
            raise ValueError(f"risk rule {self.id}: give stages or das")
        if self.high_run_days is not None and self.high_run_days < self.min_run_days:
            raise ValueError(f"risk rule {self.id}: high_run_days < min_run_days")
        return self


class Deltas(BaseModel):
    """Restate a parent pack instead of copying it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    season_scale: Optional[float] = Field(default=None, gt=0.5, lt=2.0)


class Blocks(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    calendar: Optional[Calendar] = None
    stages: Optional[Stages] = None
    curves: Optional[Curves] = None
    harvest: Optional[Harvest] = None
    physiology: Optional[Physiology] = None
    grouping: Optional[Grouping] = None
    yield_prior: Optional[YieldPrior] = None
    risk_rules: Optional[tuple[RiskRule, ...]] = None
    deltas: Optional[Deltas] = None


BLOCK_NAMES = ("calendar", "stages", "curves", "harvest", "physiology", "grouping", "yield_prior")
# A crop answer is only as good as these. Missing any -> readiness L0.
REQUIRED_BLOCKS = ("calendar", "stages")


class Pack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = SCHEMA_VERSION
    crop: str
    level: Level
    scope_id: str                                          # "national", a zone_id, a state name, ...
    perennial: bool = False
    common: Blocks = Blocks()
    seasons: dict[Season, Blocks] = {}

    @model_validator(mode="after")
    def _scope_matches_level(self):
        if self.level == "national" and self.scope_id != "national":
            raise ValueError("a national pack must have scope_id 'national'")
        if self.level != "national" and self.scope_id == "national":
            raise ValueError("only a national pack may use scope_id 'national'")
        return self

    @property
    def key(self) -> str:
        return f"{self.crop}@{self.level}:{self.scope_id}"
