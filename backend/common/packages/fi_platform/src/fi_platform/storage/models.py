"""Storage models: what the platform keeps per parcel (WP3).

PostGIS-ready by construction:
  * IDs are strings (``pcl_…``, ``obs_…``), never Mongo ObjectIds;
  * geometry is GeoJSON in WGS84 (EPSG:4326), which maps to a PostGIS ``geometry`` column;
  * every field is a plain scalar, date, or a small JSON object (``evidence``, ``versions``),
    so each model maps to one table with a few JSONB columns.

Alerts are risk windows, never detections: an alert says weather and crop stage favour
something, with its evidence and an expiry. Nothing here carries a rupee amount.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 1

GEOMETRY_TYPES = ("Point", "Polygon", "MultiPolygon")
ParcelSource = Literal["farmer", "dealer", "agristack", "cadastral", "delineation_suggested"]
PixelClass = Literal["village_context", "field_scalar", "field_map"]
SowingType = Literal["direct_sowing", "transplanting", "ratoon"]
ObservationKind = Literal["declared_crop", "sowing_date", "photo", "yield", "loss"]
ReviewStatus = Literal["pending", "accepted", "rejected"]
AlertType = Literal["stage_change", "pest_risk_window", "disease_risk_window", "heavy_rain",
                    "heat", "dry_spell", "stress_detected"]
Severity = Literal["low", "moderate", "high"]


def normalize_geometry(g: dict) -> dict:
    """Bare GeoJSON Point/Polygon/MultiPolygon (a Feature is unwrapped)."""
    if not isinstance(g, dict):
        raise ValueError("geometry must be a GeoJSON object")
    if g.get("type") == "Feature":
        g = g.get("geometry") or {}
    if g.get("type") not in GEOMETRY_TYPES or not g.get("coordinates"):
        raise ValueError(f"geometry must be GeoJSON {', '.join(GEOMETRY_TYPES)} with coordinates")
    return {"type": g["type"], "coordinates": g["coordinates"]}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def stable_id(prefix: str, *parts: Any) -> str:
    """Deterministic ID from its natural key, so a repeated write is the same record."""
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    schema_version: int = SCHEMA_VERSION


class Lgd(BaseModel):
    """Geography key shared with AgriBegri. Names until LGD codes are loaded (brief §9)."""
    model_config = ConfigDict(extra="forbid")
    state: Optional[str] = None
    district: Optional[str] = None
    taluka: Optional[str] = None
    village: Optional[str] = None
    state_code: Optional[str] = None
    district_code: Optional[str] = None
    taluka_code: Optional[str] = None
    village_code: Optional[str] = None


class Parcel(_Model):
    parcel_id: str = Field(default_factory=lambda: new_id("pcl"))
    tenant: str = "default"
    external_ref: Optional[str] = None
    geometry: dict
    area_ha: Optional[float] = Field(default=None, ge=0)
    lgd: Lgd = Field(default_factory=Lgd)
    source: ParcelSource = "farmer"
    boundary_confirmed: bool = True
    pixel_class: Optional[PixelClass] = None
    declared_crop: Optional[str] = None
    declared_sowing: Optional[date] = None
    # The farmer's expected harvest: monitoring runs from sowing to this date (plus a short grace).
    declared_harvest: Optional[date] = None
    # How the crop was established. For transplanting the declared date is the transplanting
    # date; for a ratoon it is the date the ratoon crop started (the previous harvest).
    sowing_type: Optional[SowingType] = None
    # active: monitored. pending_boundary: a pin or suggested outline awaiting a human.
    # rejected: failed viability or land cover (kept so a repeated request gets the same answer).
    status: Literal["active", "pending_boundary", "rejected", "retired"] = "active"
    verdicts: dict = Field(default_factory=dict)       # viability, land_cover, pixel_budget, lgd
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @field_validator("geometry")
    @classmethod
    def _geojson(cls, g: dict) -> dict:
        return normalize_geometry(g)

    @model_validator(mode="after")
    def _suggested_needs_confirmation(self):
        # Decision 4.4: the Farm line never auto-delineates; a suggestion waits for a human.
        if self.source == "delineation_suggested" and self.boundary_confirmed:
            raise ValueError("a delineation-suggested boundary starts unconfirmed")
        return self


class ParcelSeasonState(_Model):
    """One raster-engine run's view of one parcel (WP7 writes these)."""
    parcel_id: str
    season: str
    year: int
    as_of: date
    run_id: str
    state_id: str = ""
    crop_declared: Optional[str] = None
    crop_observed: Optional[str] = None
    sowing_p10: Optional[date] = None
    sowing_p50: Optional[date] = None
    sowing_p90: Optional[date] = None
    stage: Optional[str] = None
    days_to_next_stage: Optional[int] = None
    health_percentile: Optional[float] = Field(default=None, ge=0, le=100)
    stress_class: Optional[str] = None
    harvest_start: Optional[date] = None
    harvest_end: Optional[date] = None
    # Multi-pick crops (cotton): expected picking events [{pick, expected, status}],
    # status done / due / upcoming against as_of. Expected dates, not observed picks.
    picks: list = Field(default_factory=list)
    low_resolution: bool = False
    pixel_class: Optional[PixelClass] = None
    das: Optional[int] = None                          # days after sowing on as_of
    # The model's own timing for this field: establishment date (the reference curve's day 0
    # fitted to the field's canopy), season stretch, fit quality, and whether it was used.
    sowing_model: dict = Field(default_factory=dict)
    last_clear_observation: Optional[date] = None
    # One entry per clear satellite look since sowing: date, das, stress class and type
    # (water stress, nutrient deficiency, waterlogging, canopy damage), index z-scores
    # against same-crop fields, stressed share of the field, whether it persisted.
    looks: list = Field(default_factory=list)
    # Village weather the run used: observed days since the window start, season totals,
    # and the forecast days (when the run was for about today).
    weather: dict = Field(default_factory=dict)
    yield_estimate: dict = Field(default_factory=dict)  # relative index; t/ha only with a district figure
    versions: dict = Field(default_factory=dict)       # model, extractor, knowledge hash
    knowledge: dict = Field(default_factory=dict)      # which level answered (readiness, matched_by)
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _key(self):
        if not self.state_id:
            object.__setattr__(self, "state_id",
                               stable_id("pst", self.parcel_id, self.season, self.year, self.as_of.isoformat()))
        # Decision 4.7 / 4.18: village-context parcels get no parcel health score.
        if self.pixel_class == "village_context" and self.health_percentile is not None:
            raise ValueError("village_context parcels carry no parcel health score")
        return self


class Observation(_Model):
    """A ground report: declared crop, sowing date, photo, yield or loss (WP9 intake)."""
    observation_id: str = Field(default_factory=lambda: new_id("obs"))
    parcel_id: str
    kind: ObservationKind
    value: dict
    observed_on: date
    reported_by: Literal["farmer", "dealer", "agent", "partner"] = "farmer"
    photo_uri: Optional[str] = None
    review_status: ReviewStatus = "pending"
    reviewed_by: Optional[str] = None
    reported_at: datetime = Field(default_factory=utcnow)


class Alert(_Model):
    """A typed alert event. ``alert_id`` doubles as the webhook ``event_id``."""
    alert_id: str = ""
    parcel_id: str
    type: AlertType
    severity: Severity
    starts: date
    expires: date
    rule_id: Optional[str] = None
    agent: Optional[str] = None
    stage: Optional[str] = None
    evidence: dict = Field(default_factory=dict)
    note: str = ""
    delivered_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _key(self):
        if self.expires < self.starts:
            raise ValueError("an alert cannot expire before it starts")
        if not self.alert_id:
            object.__setattr__(self, "alert_id", stable_id(
                "alr", self.parcel_id, self.type, self.rule_id or "", self.starts.isoformat()))
        return self


class GroundTruth(_Model):
    """A reviewed label for one parcel-season: the training and calibration record."""
    parcel_id: str
    season: str
    year: int
    gt_id: str = ""
    crop: Optional[str] = None
    sowing_date: Optional[date] = None
    yield_t_ha: Optional[float] = Field(default=None, ge=0)
    observation_ids: tuple[str, ...] = ()
    reviewer: Optional[str] = None
    accepted_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _key(self):
        if not self.gt_id:
            object.__setattr__(self, "gt_id", stable_id("gt", self.parcel_id, self.season, self.year))
        return self


RasterProduct = Literal["ndvi", "ndre", "ndmi", "ndwi", "anomaly", "stress_class", "vh", "vv", "sowing_doy", "stage",
                        "crop_map", "rgb", "other"]


class ParcelRaster(_Model):
    """One archived GeoTIFF of a monitored parcel at one timestamp (Farm Monitoring).

    The pixels live in the blob store (the Supabase bucket in production) under
    ``blob_key``; this record is the index: what, when, from which sensor and run.
    One record per parcel, product and date, so re-archiving a run replaces it.
    """
    raster_id: str = ""
    parcel_id: str
    tenant: str = "default"
    product: RasterProduct
    observed_on: Optional[date] = None             # scene date; None for season composites
    season: Optional[str] = None
    year: Optional[int] = None
    sensor: Optional[str] = None
    clear_fraction: Optional[float] = Field(default=None, ge=0, le=1)
    blob_key: str
    blob_store: str = "local"                      # "supabase" or "local"
    content_type: str = "image/tiff"
    size_bytes: int = Field(default=0, ge=0)
    sha256: str = ""
    bounds: Optional[list] = None                  # [[south, west], [north, east]]
    crop: Optional[str] = None                     # crop information at this timestamp
    stage: Optional[str] = None
    source_run: Optional[str] = None               # monitoring job / state-updater run id
    meta: dict = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _key(self):
        if not self.raster_id:
            object.__setattr__(self, "raster_id", stable_id(
                "rst", self.parcel_id, self.product, self.observed_on.isoformat() if self.observed_on else "season",
                self.season or "", self.year or ""))
        return self


def village_key(lgd: "Lgd | dict") -> str:
    """The village's key: its LGD code when known, else ``state|district|village`` in lower case."""
    d = lgd.model_dump() if isinstance(lgd, Lgd) else dict(lgd or {})
    if d.get("village_code"):
        return str(d["village_code"])
    parts = [str(d.get(k) or "").strip().lower() for k in ("state", "district", "village")]
    return "|".join(parts) if any(parts) else "unplaced"


class VillageBaseline(_Model):
    """A village's season context (WP6): what each parcel is compared against.

    Written by the parcel state updater from the same engine run as the parcel
    states: the village's cropland curve against its 2019-2025 normal, the
    monsoon onset, and the cohort of monitored parcels (sowing spread, stages,
    stress counts). Village-level only; never a parcel claim.
    """
    baseline_id: str = ""
    village_key: str
    lgd: Lgd = Field(default_factory=Lgd)
    season: str
    year: int
    as_of: date
    run_id: str
    parcel_count: int = 0
    village_condition: Optional[dict] = None       # status, current vs normal_median / p25 / p75 on onset offsets
    onset: Optional[dict] = None
    cohort: dict = Field(default_factory=dict)      # per crop: n, sowing p10/p50/p90, stage and stress counts
    risk_summary: dict = Field(default_factory=dict)
    knowledge: dict = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _key(self):
        if not self.baseline_id:
            object.__setattr__(self, "baseline_id", stable_id("vbl", self.village_key, self.season, self.year,
                                                              self.as_of.isoformat()))
        return self
