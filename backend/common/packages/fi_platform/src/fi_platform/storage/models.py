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
                    "heat", "dry_spell", "stress_detected",
                    # Stage-aware heat / cold windows from crop rules (S5): weather at a sensitive stage.
                    "heat_stress_window", "cold_stress_window"]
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
    # Readable farm name, unique per tenant: state code + running number, e.g. "TG_Farm_001".
    # Assigned by the Field Registry; parcel_id stays the stable key.
    farm_code: Optional[str] = None
    # The farmer's name when the client gives it; editable later.
    farmer_name: Optional[str] = None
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
    # S18: the boundary version in use (1 = as registered); a person-accepted correction raises it.
    boundary_version: int = 1
    verdicts: dict = Field(default_factory=dict)       # viability, land_cover, pixel_budget, lgd
    # Who may see the parcel inside a tenant: the client organisation and the console login that
    # registered it. An organisation head sees all of the organisation's parcels, a field executive
    # only their own. None on parcels registered before organisations existed.
    org_id: Optional[str] = None
    registered_by: Optional[str] = None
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
    # The harvest as seen from space (canopy back near bare soil after the peak), or None.
    harvest_observed: Optional[date] = None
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
    # Cloud gap fills on this parcel's Sentinel-2 dates: date, kind (partial / heavy /
    # invalid_optical), cloud and haze share, confidence, filled and expected NDVI, how the
    # pattern was made. Display only: stress, yield and timing use real looks.
    gap_fills: list = Field(default_factory=list)
    # Village weather the run used: observed days since the window start, season totals,
    # and the forecast days (when the run was for about today).
    weather: dict = Field(default_factory=dict)
    yield_estimate: dict = Field(default_factory=dict)  # relative index; t/ha only with a district figure
    versions: dict = Field(default_factory=dict)       # model, extractor, knowledge hash
    knowledge: dict = Field(default_factory=dict)      # which level answered (readiness, matched_by)
    # Thermal time (S6): growing degree days since sowing, the base temperature and the stage
    # clock the crop's pack uses ("das" or "gdd"). Village temperature; context for the stage.
    phenology_clock: dict = Field(default_factory=dict)
    # Water adequacy (S14): WRSI since sowing and MAI over 4 weeks from the village water balance,
    # with the soil capacity used and where it came from (soil map or default).
    water: dict = Field(default_factory=dict)
    # Boundary check (S18): status, review stage and pixels used, from this run's check of the line.
    boundary: dict = Field(default_factory=dict)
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
    # Drought panel (S3 + S13): separate indicators with their own status; no combined score.
    drought: dict = Field(default_factory=dict)
    # D-2: one row per member parcel (org_id, registered_by, crop, sowing, stage, stress, active
    # risk agents). The API rebuilds the cohort from the rows the caller may see; never served raw.
    members: list[dict] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _key(self):
        if not self.baseline_id:
            object.__setattr__(self, "baseline_id", stable_id("vbl", self.village_key, self.season, self.year,
                                                              self.as_of.isoformat()))
        return self


# ------------------------------------------------------------------ ESG & Carbon (DMRV)
# Statuses an evidence item moves through (DMRV blueprint 10.1). The software never sets
# the external ones on its own: an external reviewer's decision is only ever recorded.
EvidenceStatus = Literal[
    "not_assessed", "missing", "available_unreviewed", "quality_checked", "sufficient_internal",
    "insufficient", "requires_field", "requires_specialist", "accepted_by_team", "submitted",
    "external_accepted", "external_rejected",
]
EvidenceKind = Literal["rs_check", "rs_product", "document", "field", "calculation", "record"]


class EsgProject(_Model):
    """One ESG or carbon programme over a set of registered parcels.

    A project can run several frameworks over the same parcels (an EUDR due-diligence
    statement and a VM0047 agroforestry programme for the same coffee estates), so the
    farms, evidence and access rules are shared rather than copied per product.
    """
    project_id: str = Field(default_factory=lambda: new_id("esg"))
    tenant: str = "default"
    org_id: Optional[str] = None
    created_by: Optional[str] = None
    name: str = Field(min_length=2, max_length=200)
    frameworks: list[str] = Field(default_factory=list)       # eudr, vm0051, vm0047, climate_risk, brsr, ...
    parcel_ids: list[str] = Field(default_factory=list)
    # The project's own area (GeoJSON Polygon / MultiPolygon, WGS84): the programme or
    # estate outline that carbon accounting, leakage belts and EUDR area statements use.
    # Drawn on the map, uploaded (GeoJSON / KML / shapefile), or the union of its farms.
    boundary: Optional[dict] = None
    boundary_source: Optional[Literal["drawn", "uploaded", "farms"]] = None
    boundary_area_ha: Optional[float] = None
    commodity: Optional[str] = None                           # EUDR relevant commodity, crop for carbon
    country: str = "IN"
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    status: Literal["active", "archived"] = "active"
    notes: Optional[str] = None
    # requirement_id -> {"status", "note", "by", "at"}: the project team's own review of each requirement.
    requirement_status: dict = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class EvidenceItem(_Model):
    """One piece of evidence for a project: a satellite check, a document, a field record.

    ``provenance`` says where it came from (datasets and versions, sensor, resolution, dates,
    algorithm); ``limitation`` says, in plain words, what it cannot establish. Generated text
    is never evidence: AI drafts live elsewhere.
    """
    evidence_id: str = Field(default_factory=lambda: new_id("evd"))
    project_id: str
    parcel_id: Optional[str] = None
    framework: str
    check: Optional[str] = None                               # e.g. "deforestation_free"; None for uploads
    requirement_ids: list[str] = Field(default_factory=list)
    kind: EvidenceKind = "rs_check"
    title: str
    verdict: Optional[str] = None
    result: dict = Field(default_factory=dict)
    provenance: dict = Field(default_factory=dict)
    limitation: Optional[str] = None
    status: EvidenceStatus = "available_unreviewed"
    created_by: Optional[str] = None
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    review_note: Optional[str] = None
    superseded: bool = False                                  # a re-run of the same check replaces it
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)



# ------------------------------------------------------------------ webhooks (WP8)
DeliveryStatus = Literal["pending", "delivered", "failed"]


class WebhookSubscription(_Model):
    """A client endpoint that receives signed events (``alert.created``) for one tenant.

    The secret signs every delivery (HMAC-SHA256); it is returned once, at creation,
    and never again. Only events created after the subscription are sent to it."""
    webhook_id: str = Field(default_factory=lambda: new_id("whk"))
    tenant: str = "default"
    url: str
    secret: str = Field(min_length=16)
    events: list[str] = Field(default_factory=lambda: ["alert.created"])
    active: bool = True
    description: Optional[str] = None
    created_by: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class WebhookDelivery(_Model):
    """One event to one subscription: idempotent on (webhook_id, event_id)."""
    delivery_id: str = ""
    webhook_id: str
    tenant: str = "default"
    event_id: str
    event_type: str = "alert.created"
    parcel_id: Optional[str] = None
    status: DeliveryStatus = "pending"
    attempts: int = 0
    last_status_code: Optional[int] = None
    last_error: Optional[str] = None
    delivered_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _key(self):
        if not self.delivery_id:
            object.__setattr__(self, "delivery_id", stable_id("whd", self.webhook_id, self.event_id))
        return self



# ------------------------------------------------------------------ boundary check (S18)
BoundaryDecision = Literal["accepted", "rejected", "asked_farmer"]


class BoundaryCheck(_Model):
    """One run's pixel-level check of one boundary (fi_core.boundary). Never changes the boundary:
    a ``suggested`` check waits for a person to accept, reject or ask the farmer."""
    check_id: str = ""
    tenant: str = "default"
    parcel_id: Optional[str] = None               # registered parcel, or None for a job field
    subject_kind: Literal["parcel", "job_field"] = "parcel"
    subject_id: str                                # parcel_id, or "<job_id>:<field_id>"
    run_id: str
    as_of: date
    season: Optional[str] = None
    year: Optional[int] = None
    status: str                                    # consistent / mixed_sowing / foreign_area / ...
    reason: str = ""
    # provisional: first time this status is seen; suggested: two runs in a row agree (review queue);
    # none: consistent or not assessable.
    review_stage: Literal["none", "provisional", "suggested"] = "none"
    shares: dict = Field(default_factory=dict)
    effective_pixels: int = 0
    inside_pixels: int = 0
    extension_pixels: int = 0
    shift_m: Optional[list] = None
    zones: list = Field(default_factory=list)
    suggested_geometry: Optional[dict] = None
    groups: Optional[dict] = None                  # FeatureCollection of pixel groups (display)
    pixel_class: Optional[str] = None
    boundary_version: int = 1
    method_version: str = ""
    decision: Optional[BoundaryDecision] = None
    decided_by: Optional[str] = None
    decided_at: Optional[datetime] = None
    decision_note: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _key(self):
        if not self.check_id:
            object.__setattr__(self, "check_id", stable_id("bcx", self.subject_id, self.run_id))
        return self


class BoundaryVersion(_Model):
    """A parcel's boundary history: v1 as registered, then each person-accepted correction."""
    version_id: str = ""
    parcel_id: str
    version: int
    geometry: dict
    area_ha: Optional[float] = None
    source: Literal["registered", "accepted_suggestion", "redrawn"] = "registered"
    check_id: Optional[str] = None
    confirmed_by: Optional[str] = None
    note: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _key(self):
        if not self.version_id:
            object.__setattr__(self, "version_id", stable_id("bvr", self.parcel_id, str(self.version)))
        return self
