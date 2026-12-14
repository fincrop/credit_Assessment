"""Field Registry (WP5): one parcel, one ``parcel_id``, whatever the source.

``register_parcel`` validates the boundary, judges whether the parcel can be
measured (viability), sets its pixel-budget class (decision 4.18) and, when a
land-cover checker is supplied, whether it is farmland at all. The result is
stored through the WP3 storage interface.

Rules from the brief:
  * idempotent on ``(tenant, external_ref)``: the same request returns the same parcel;
  * the Farm line never auto-delineates (decision 4.4): a pin gets at most a
    *suggested* outline, stored unconfirmed until a human confirms it;
  * a rejected parcel is still stored, so a repeat request gets the same answer,
    but only ``active`` parcels are monitored.

Satellite-backed steps (land cover, boundary suggestion) are passed in as
callables, so this module has no Earth Engine dependency and is tested offline.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, Optional

from fi_platform.storage import Conflict, Lgd, Parcel, Storage, normalize_geometry

from farm_monitoring.registry.farm_code import next_farm_code

from utils.parcel_viability import MARGINAL, NOT_VIABLE, assess_parcel_viability
from config import PipelineConfig
from data_acquisition.footprint import reduction_footprint
from utils.geometry_utils import GeometryUtils

logger = logging.getLogger(__name__)

REGISTRY_VERSION = "parcel_registry_v1"

LandCoverCheck = Callable[[Dict[str, Any], Optional[float]], Dict[str, Any]]
BoundarySuggester = Callable[[float, float, Optional[float]], Optional[Dict[str, Any]]]


class RegistrationError(ValueError):
    """The request itself is unusable (no geometry and no pin, or a bad pin)."""


@dataclass
class RegistrationRequest:
    tenant: str = "default"
    external_ref: Optional[str] = None
    farmer_name: Optional[str] = None
    geometry: Optional[Dict[str, Any]] = None
    pin: Optional[Dict[str, float]] = None            # {"lat": .., "lon": ..}
    area_ha: Optional[float] = None                   # registered / declared area
    declared_crop: Optional[str] = None
    declared_sowing: Optional[date] = None
    declared_harvest: Optional[date] = None
    sowing_type: Optional[str] = None                 # direct_sowing | transplanting | ratoon
    lgd: Dict[str, Any] = field(default_factory=dict)
    source: str = "farmer"
    org_id: Optional[str] = None                      # client organisation of the registering login
    registered_by: Optional[str] = None               # the console login that registered it


@dataclass
class RegistrationResult:
    parcel: Parcel
    created: bool                                     # False: idempotent replay of an earlier request

    def to_dict(self) -> Dict[str, Any]:
        p = self.parcel
        return {
            "parcel_id": p.parcel_id,
            "external_ref": p.external_ref,
            "farm_code": p.farm_code,
            "farmer_name": p.farmer_name,
            "created": self.created,
            "status": p.status,
            "boundary_confirmed": p.boundary_confirmed,
            "source": p.source,
            "pixel_class": p.pixel_class,
            "geometry": p.geometry,
            "area_ha": p.area_ha,
            "lgd": p.lgd.model_dump(exclude_none=True),
            "verdicts": p.verdicts,
            "declared_crop": p.declared_crop,
            "declared_sowing": p.declared_sowing.isoformat() if p.declared_sowing else None,
            "declared_harvest": p.declared_harvest.isoformat() if p.declared_harvest else None,
            "sowing_type": p.sowing_type,
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }


# ------------------------------------------------------------------ pixel budget (decision 4.18)
def pixel_class(area_ha: Optional[float], interior_pixels: Optional[int], viability_outcome: str) -> str:
    small_ha = float(getattr(PipelineConfig, "PIXEL_CLASS_SMALL_PLOT_HA", 0.3))
    scalar_min = int(getattr(PipelineConfig, "PIXEL_CLASS_SCALAR_MIN_PIXELS", 8))
    map_min = int(getattr(PipelineConfig, "PIXEL_CLASS_MAP_MIN_PIXELS", 30))
    px = interior_pixels if interior_pixels is not None else int((area_ha or 0) / 0.01)
    if viability_outcome in (MARGINAL, NOT_VIABLE) or (area_ha or 0) < small_ha or px < scalar_min:
        return "village_context"
    return "field_map" if px >= map_min else "field_scalar"


def _canonical(geometry: Optional[Dict[str, Any]]) -> str:
    return json.dumps(geometry, sort_keys=True, separators=(",", ":")) if geometry else ""


def _lgd(raw: Dict[str, Any]) -> Lgd:
    names = {k: (str(v).strip() or None) if v is not None else None for k, v in (raw or {}).items()
             if k in Lgd.model_fields}
    return Lgd(**names)


def _lgd_verdict(lgd: Lgd) -> Dict[str, Any]:
    tagged = bool(lgd.state and lgd.district)
    return {
        "tagged": tagged,
        "level": "village" if lgd.village else "taluka" if lgd.taluka else "district" if tagged else None,
        "has_codes": bool(lgd.village_code or lgd.district_code),
        "note": None if tagged else "No state/district given: monitoring falls back to national knowledge.",
    }


# ------------------------------------------------------------------ the checks
def _assess(parcel: Parcel, land_cover: Optional[LandCoverCheck]) -> Parcel:
    """Viability, pixel class and (optionally) land cover for a parcel with a polygon."""
    verdicts = dict(parcel.verdicts)
    geom = parcel.geometry
    geometry_ha: Optional[float] = None
    interior: Optional[int] = None
    if geom.get("type") != "Point":
        qa = GeometryUtils.validate_farm_geometry(geom, None)
        if not qa.get("ok") or qa.get("geometry") is None:
            verdicts["geometry"] = {"ok": False, "reason": qa.get("reason")}
            verdicts["viability"] = {"outcome": NOT_VIABLE, "reason": f"Unusable boundary ({qa.get('reason')})."}
            return parcel.model_copy(update={"verdicts": verdicts, "status": "rejected",
                                             "pixel_class": None})
        geometry_ha = float(qa["area_ha"])
        _, fp = reduction_footprint(qa["geometry"],
                                    inset_m=float(getattr(PipelineConfig, "FOOTPRINT_INSET_M", 5.0)),
                                    min_pixels=int(getattr(PipelineConfig, "FOOTPRINT_MIN_PIXELS", 8)))
        interior = fp.get("approx_pixels")
        verdicts["geometry"] = {"ok": True, "area_ha": round(geometry_ha, 4), "interior_pixels": interior,
                                "footprint": fp.get("method")}

    viability = assess_parcel_viability(registered_ha=parcel.area_ha, geometry_ha=geometry_ha)
    verdicts["viability"] = viability
    cls = pixel_class(geometry_ha or parcel.area_ha, interior, viability["outcome"])
    verdicts["pixel_budget"] = {"class": cls, "interior_pixels": interior,
                                "health_score": cls != "village_context"}

    status = "active" if parcel.boundary_confirmed else "pending_boundary"
    if viability["outcome"] == NOT_VIABLE:
        status = "rejected"
    elif land_cover is not None and parcel.boundary_confirmed and geom.get("type") != "Point":
        try:
            lc = land_cover(geom, geometry_ha or parcel.area_ha)
        except Exception as exc:  # noqa: BLE001 - a satellite outage must not lose the registration
            logger.warning("land-cover check failed for %s: %s", parcel.parcel_id, exc)
            lc = {"outcome": "error", "reason": f"Land-cover check failed: {exc}"}
        verdicts["land_cover"] = {k: lc.get(k) for k in ("outcome", "class", "confidence", "reason", "gate_version")
                                  if k in lc}
        if lc.get("outcome") == "reject":
            status = "rejected"
    else:
        verdicts.setdefault("land_cover", {"outcome": "pending",
                                           "reason": "Run POST /v1/parcels/{id}/verify to check land cover."})
    verdicts["registry_version"] = REGISTRY_VERSION
    return parcel.model_copy(update={"verdicts": verdicts, "status": status, "pixel_class": cls})


# ------------------------------------------------------------------ entry points
def register_parcel(req: RegistrationRequest, store: Storage, *,
                    land_cover: Optional[LandCoverCheck] = None,
                    suggest_boundary: Optional[BoundarySuggester] = None) -> RegistrationResult:
    if req.geometry is None and not req.pin:
        raise RegistrationError("give a boundary (geometry) or a pin with an area")
    if req.declared_sowing and req.declared_harvest and req.declared_harvest <= req.declared_sowing:
        raise RegistrationError("the harvest date must be after the sowing date")

    pin_only = req.geometry is None
    if pin_only:
        try:
            lat, lon = float(req.pin["lat"]), float(req.pin["lon"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RegistrationError("pin needs numeric lat and lon") from exc
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise RegistrationError("pin is outside valid coordinates")
        if not req.area_ha or req.area_ha <= 0:
            raise RegistrationError("a pin needs the parcel's area (area_ha)")
        geometry: Dict[str, Any] = {"type": "Point", "coordinates": [lon, lat]}
    else:
        try:
            geometry = normalize_geometry(req.geometry)
        except ValueError as exc:
            raise RegistrationError(str(exc)) from exc

    # Idempotency on (tenant, external_ref).
    if req.external_ref:
        old = store.parcels.by_external_ref(req.tenant, req.external_ref)
        if old is not None and old.org_id != req.org_id:
            # Never hand one organisation's parcel to another: the name is simply taken.
            raise Conflict(f"external_ref {req.external_ref!r} is already in use")
        if old is not None:
            same = (pin_only and old.verdicts.get("request", {}).get("pin") == [lon, lat]) or \
                   (not pin_only and old.verdicts.get("request", {}).get("geometry") == _canonical(geometry))
            if same:
                return RegistrationResult(old, created=False)
            raise Conflict(f"external_ref {req.external_ref!r} is already registered as {old.parcel_id} "
                           "with a different boundary")

    lgd = _lgd(req.lgd)
    request_key = {"pin": [lon, lat]} if pin_only else {"geometry": _canonical(geometry)}
    verdicts: Dict[str, Any] = {"request": request_key, "lgd": _lgd_verdict(lgd)}

    if pin_only:
        suggestion = None
        if suggest_boundary is not None:
            try:
                suggestion = suggest_boundary(lat, lon, req.area_ha)
            except Exception as exc:  # noqa: BLE001
                logger.warning("boundary suggestion failed at %.5f,%.5f: %s", lat, lon, exc)
        verdicts["boundary"] = {
            "suggested": suggestion is not None,
            "note": ("Suggested outline from delineation; confirm or redraw it before monitoring starts."
                     if suggestion else "Pin only; draw or confirm a boundary before monitoring starts."),
        }
        parcel = Parcel(tenant=req.tenant, external_ref=req.external_ref,
                        geometry=suggestion or geometry, area_ha=req.area_ha, lgd=lgd,
                        source="delineation_suggested", boundary_confirmed=False,
                        declared_crop=req.declared_crop, declared_sowing=req.declared_sowing,
                        declared_harvest=req.declared_harvest, sowing_type=req.sowing_type,
                        status="pending_boundary", verdicts=verdicts,
                        org_id=req.org_id, registered_by=req.registered_by)
    else:
        parcel = Parcel(tenant=req.tenant, external_ref=req.external_ref, geometry=geometry,
                        area_ha=req.area_ha, lgd=lgd, source=req.source, boundary_confirmed=True,
                        declared_crop=req.declared_crop, declared_sowing=req.declared_sowing,
                        declared_harvest=req.declared_harvest, sowing_type=req.sowing_type,
                        verdicts=verdicts, org_id=req.org_id, registered_by=req.registered_by)

    farmer = (req.farmer_name or "").strip() or None
    parcel = parcel.model_copy(update={"farm_code": next_farm_code(store, req.tenant, lgd.state),
                                       "farmer_name": farmer})
    parcel = _assess(parcel, land_cover)
    return RegistrationResult(store.parcels.put(parcel), created=True)


def set_farmer_name(parcel_id: str, store: Storage, farmer_name: Optional[str]) -> Parcel:
    """Record (or clear, with None / blank) the farmer's name on a parcel."""
    parcel = store.parcels.get(parcel_id)
    if parcel is None:
        raise KeyError(parcel_id)
    name = (farmer_name or "").strip() or None
    return store.parcels.put(parcel.model_copy(update={"farmer_name": name}))


def confirm_boundary(parcel_id: str, store: Storage, *, geometry: Optional[Dict[str, Any]] = None,
                     confirmed_by: str = "farmer", land_cover: Optional[LandCoverCheck] = None) -> Parcel:
    """A human accepts the suggested outline (geometry=None) or supplies their own."""
    parcel = store.parcels.get(parcel_id)
    if parcel is None:
        raise KeyError(parcel_id)
    new_geom = normalize_geometry(geometry) if geometry else parcel.geometry
    if new_geom.get("type") == "Point":
        raise RegistrationError("a pin cannot be confirmed as a boundary; send the drawn polygon")
    source = parcel.source if geometry is None else ("dealer" if confirmed_by == "dealer" else "farmer")
    if source == "delineation_suggested":
        source = "farmer" if confirmed_by not in ("dealer", "agristack", "cadastral") else confirmed_by
    verdicts = dict(parcel.verdicts)
    verdicts["boundary"] = {"suggested": parcel.source == "delineation_suggested", "confirmed_by": confirmed_by,
                            "redrawn": geometry is not None}
    verdicts.pop("land_cover", None)
    updated = parcel.model_copy(update={"geometry": new_geom, "source": source, "boundary_confirmed": True,
                                        "status": "active", "verdicts": verdicts})
    return store.parcels.put(_assess(Parcel.model_validate(updated.model_dump()), land_cover))


def verify_parcel(parcel_id: str, store: Storage, land_cover: LandCoverCheck) -> Parcel:
    """Re-run the checks with land cover (POST /v1/parcels/{id}/verify)."""
    parcel = store.parcels.get(parcel_id)
    if parcel is None:
        raise KeyError(parcel_id)
    if not parcel.boundary_confirmed:
        raise RegistrationError("confirm the boundary before verifying land cover")
    verdicts = {k: v for k, v in parcel.verdicts.items() if k != "land_cover"}
    return store.parcels.put(_assess(parcel.model_copy(update={"verdicts": verdicts}), land_cover))


# ------------------------------------------------------------------ boundary check review (S18)
def decide_boundary_check(parcel_id: str, check_id: str, store: Storage, *, decision: str,
                          decided_by: Optional[str], note: Optional[str] = None,
                          geometry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A person's answer to a boundary check (decision 4.4: the check only suggests).

    accepted      the suggested line (or the line the person drew instead) becomes the parcel's new
                  boundary version; the parcel is re-assessed like a new registration (land cover
                  must be verified again) and the next monitoring run uses it
    rejected      the drawn line stands; the same finding is not queued again for this version
    asked_farmer  a photo / field check is requested; nothing changes yet
    """
    from fi_platform.storage import BoundaryVersion

    parcel = store.parcels.get(parcel_id)
    check = store.boundary_checks.get(check_id)
    if parcel is None or check is None or check.parcel_id != parcel_id:
        raise KeyError(check_id)
    if decision not in ("accepted", "rejected", "asked_farmer"):
        raise RegistrationError(f"unknown decision {decision!r}")
    if check.decision in ("accepted", "rejected"):
        raise RegistrationError(f"this check was already {check.decision}")
    out: Dict[str, Any] = {"check_id": check_id, "decision": decision}
    if decision == "accepted":
        new_geom = normalize_geometry(geometry) if geometry else check.suggested_geometry
        if not new_geom:
            raise RegistrationError("this check has no suggested boundary; draw the corrected line instead")
        if new_geom.get("type") not in ("Polygon", "MultiPolygon"):
            raise RegistrationError("a boundary must be a polygon")
        if not store.boundary_versions.for_parcel(parcel_id):
            store.boundary_versions.add(BoundaryVersion(parcel_id=parcel_id, version=parcel.boundary_version,
                                                        geometry=parcel.geometry, area_ha=parcel.area_ha,
                                                        source="registered"))
        version = parcel.boundary_version + 1
        verdicts = {k: v for k, v in parcel.verdicts.items() if k != "land_cover"}
        verdicts["boundary"] = {"suggested": False, "confirmed_by": decided_by, "redrawn": geometry is not None,
                                "from_check": check_id, "version": version}
        updated = _assess(Parcel.model_validate(parcel.model_copy(update={
            "geometry": new_geom, "boundary_version": version, "verdicts": verdicts}).model_dump()), None)
        saved = store.parcels.put(updated)
        store.boundary_versions.add(BoundaryVersion(
            parcel_id=parcel_id, version=version, geometry=new_geom,
            area_ha=(saved.verdicts.get("geometry") or {}).get("area_ha"),
            source="redrawn" if geometry else "accepted_suggestion", check_id=check_id,
            confirmed_by=decided_by, note=note))
        out.update({"boundary_version": version, "parcel": saved.model_dump(mode="json")})
    store.boundary_checks.decide(check_id, decision, decided_by, note)
    return out
