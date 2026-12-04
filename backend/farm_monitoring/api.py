"""Farm Monitoring endpoints: the Field Registry (WP5) and the per-parcel GeoTIFF archive.

    POST /v1/parcels                         register (idempotent on external_ref)
    GET  /v1/parcels                         the tenant's parcels (operator console)
    GET  /v1/parcels/{parcel_id}
    PATCH /v1/parcels/{parcel_id}            set or clear the farmer's name
    POST /v1/parcels/{parcel_id}/confirm-boundary
    POST /v1/parcels/{parcel_id}/verify      land-cover gate over the polygon (slow: satellite pull)
    GET  /v1/parcels/{parcel_id}/state       latest parcel state (WP7)
    GET  /v1/parcels/{parcel_id}/timeseries  every stored state, oldest first
    GET  /v1/parcels/{parcel_id}/alerts      pest / disease risk windows (WP8; never detections)
    GET  /v1/parcels/{parcel_id}/rasters     archived GeoTIFFs per timestamp (Supabase bucket)
    GET  /v1/villages/{key}/baseline         village baseline (WP6); also /v1/villages/baseline?state=&district=&village=
    GET  /v1/parcels/{parcel_id}/rasters/{raster_id}/file
    GET  /v1/parcels/{parcel_id}/rasters/{raster_id}/preview.png   coloured, cut to the farm boundary
    GET  /v1/parcels/{parcel_id}/rasters/{raster_id}/values.json   values on a coarse grid, for map hover
    GET  /v1/parcels/{parcel_id}/dashboard   everything the farm page shows except pixels, in one fast call
    POST /v1/farm-monitoring/runs            update parcel state + archive (background)
    GET  /v1/farm-monitoring/runs/{run_id}   progress of a run started here
    GET  /v1/farm-monitoring/runs?parcel_id= the parcel's latest run started here
    GET  /v1/farm-monitoring/crops           crops the Knowledge Library knows, with their local names
    GET  /v1/farm-monitoring/storage         which backends are in use (names only)

Records live in Supabase Postgres when DATABASE_URL is set (else Mongo); GeoTIFFs
in the Supabase Storage bucket (else a local folder).

Storage, the land-cover check and the boundary suggester are FastAPI
dependencies, so tests (and later tenants) can swap them.
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import Any, Dict, Optional

import logging
import threading
import uuid
from collections import OrderedDict

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ who is asking (organisations)
# The scope headers, their ContextVar and the async dependency are shared with the other
# components (common/request_scope.py); the parcel-specific check stays here.
from request_scope import Scope, _SCOPE, read_scope as _read_scope  # noqa: E402,F401


def _visible(parcel) -> bool:
    s = _SCOPE.get()
    if s.org and parcel.org_id != s.org:
        return False
    if s.user and parcel.registered_by != s.user:
        return False
    return True


router = APIRouter(prefix="/v1/parcels", tags=["parcels"], dependencies=[Depends(_read_scope)])


class Pin(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class ParcelIn(BaseModel):
    external_ref: Optional[str] = Field(default=None, max_length=200)
    farmer_name: Optional[str] = Field(default=None, max_length=200)
    geometry: Optional[Dict[str, Any]] = None
    pin: Optional[Pin] = None
    area_ha: Optional[float] = Field(default=None, gt=0)
    declared_crop: Optional[str] = None
    declared_sowing: Optional[date] = None
    declared_harvest: Optional[date] = None
    sowing_type: Optional[str] = Field(default=None, pattern="^(direct_sowing|transplanting|ratoon)$")
    state: Optional[str] = None
    district: Optional[str] = None
    taluka: Optional[str] = None
    village: Optional[str] = None
    state_code: Optional[str] = None
    district_code: Optional[str] = None
    taluka_code: Optional[str] = None
    village_code: Optional[str] = None
    source: str = Field(default="farmer", pattern="^(farmer|dealer|agristack|cadastral)$")


class FarmerIn(BaseModel):
    farmer_name: Optional[str] = Field(default=None, max_length=200)   # blank / null clears it


class ConfirmIn(BaseModel):
    geometry: Optional[Dict[str, Any]] = None        # omit to accept the suggested outline
    confirmed_by: str = Field(default="farmer", pattern="^(farmer|dealer|agristack|cadastral|agent)$")


def _default_storage():
    from request_scope import shared_storage

    return shared_storage()


def get_storage():
    return _default_storage()


def get_land_cover():
    from farm_monitoring.registry.satellite import land_cover_check

    return land_cover_check


def get_suggester():
    from farm_monitoring.registry.satellite import suggest_boundary

    return suggest_boundary


def _tenant(x_tenant: Optional[str]) -> str:
    return (x_tenant or "default").strip() or "default"


def _owned(store, parcel_id: str, tenant: str):
    parcel = store.parcels.get(parcel_id)
    if parcel is None or parcel.tenant != tenant or not _visible(parcel):
        raise HTTPException(status_code=404, detail="parcel not found")
    if not parcel.farm_code:
        # Parcels registered before readable names existed get theirs on first read.
        from farm_monitoring.registry.farm_code import backfill_farm_codes

        backfill_farm_codes(store, tenant)
        parcel = store.parcels.get(parcel_id) or parcel
    return parcel


def _out(parcel) -> Dict[str, Any]:
    from farm_monitoring.registry.service import RegistrationResult

    out = RegistrationResult(parcel, created=False).to_dict()
    out.pop("created")
    return out


@router.post("", status_code=201)
def create_parcel(body: ParcelIn, response: Response,
                  verify: bool = Query(False, description="Also run the land-cover gate now (slow)"),
                  x_tenant: Optional[str] = Header(default=None),
                  store=Depends(get_storage), land_cover=Depends(get_land_cover),
                  suggester=Depends(get_suggester)) -> Dict[str, Any]:
    from fi_platform.storage import Conflict

    from farm_monitoring.registry.service import RegistrationError, RegistrationRequest, register_parcel

    lgd = {k: getattr(body, k) for k in ("state", "district", "taluka", "village", "state_code",
                                         "district_code", "taluka_code", "village_code")}
    req = RegistrationRequest(tenant=_tenant(x_tenant), external_ref=body.external_ref,
                              farmer_name=body.farmer_name,
                              geometry=body.geometry, pin=body.pin.model_dump() if body.pin else None,
                              area_ha=body.area_ha, declared_crop=body.declared_crop,
                              declared_sowing=body.declared_sowing, declared_harvest=body.declared_harvest,
                              sowing_type=body.sowing_type, lgd=lgd, source=body.source,
                              org_id=_SCOPE.get().actor_org, registered_by=_SCOPE.get().actor)
    try:
        res = register_parcel(req, store, land_cover=land_cover if verify else None,
                              suggest_boundary=suggester if body.geometry is None else None)
    except RegistrationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not res.created:
        response.status_code = 200
    return res.to_dict()


@router.get("/{parcel_id}")
def read_parcel(parcel_id: str, x_tenant: Optional[str] = Header(default=None),
                store=Depends(get_storage)) -> Dict[str, Any]:
    return _out(_owned(store, parcel_id, _tenant(x_tenant)))


@router.patch("/{parcel_id}")
def update_parcel(parcel_id: str, body: FarmerIn, x_tenant: Optional[str] = Header(default=None),
                  store=Depends(get_storage)) -> Dict[str, Any]:
    """Edit the farm's details a client may change after registration (today: the farmer's name)."""
    from farm_monitoring.registry.service import set_farmer_name

    _owned(store, parcel_id, _tenant(x_tenant))
    return _out(set_farmer_name(parcel_id, store, body.farmer_name))


@router.post("/{parcel_id}/confirm-boundary")
def confirm_parcel_boundary(parcel_id: str, body: ConfirmIn, x_tenant: Optional[str] = Header(default=None),
                            store=Depends(get_storage)) -> Dict[str, Any]:
    from farm_monitoring.registry.service import RegistrationError, confirm_boundary

    _owned(store, parcel_id, _tenant(x_tenant))
    try:
        parcel = confirm_boundary(parcel_id, store, geometry=body.geometry, confirmed_by=body.confirmed_by)
    except (RegistrationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _out(parcel)


@router.post("/{parcel_id}/verify")
def verify_parcel_land_cover(parcel_id: str, x_tenant: Optional[str] = Header(default=None),
                             store=Depends(get_storage), land_cover=Depends(get_land_cover)) -> Dict[str, Any]:
    from farm_monitoring.registry.service import RegistrationError, verify_parcel

    _owned(store, parcel_id, _tenant(x_tenant))
    try:
        parcel = verify_parcel(parcel_id, store, land_cover)
    except RegistrationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _out(parcel)


# ------------------------------------------------------------------ Farm Monitoring: console + archive
def get_blobs():
    from farm_monitoring.archive import default_blob_store

    return default_blob_store()


_SCORED_LOOKS = ("healthy", "mild", "moderate", "severe")
_RISK_WINDOW_TYPES = ("pest_risk_window", "disease_risk_window")


def _parcel_summary(store, parcel, today: date) -> Dict[str, Any]:
    """What the farm list shows per farm, from the latest stored state and alerts (no imagery).

    `health` is the latest look scored against the village cohort or the crop reference;
    it stays None for village-context parcels and when no look could be compared."""
    latest = store.states.latest(parcel.parcel_id)
    alerts = store.alerts.for_parcel(parcel.parcel_id)
    windows = [a for a in alerts if a.type in _RISK_WINDOW_TYPES]
    out: Dict[str, Any] = {
        "monitored": latest is not None,
        "risk_windows_open": sum(1 for a in windows if a.starts <= today <= a.expires),
        "risk_windows_upcoming": sum(1 for a in windows if a.starts > today),
        "risk_windows_season": len(windows),
    }
    if latest is None:
        return out
    looks = latest.looks or []
    scored = [lk for lk in looks if (lk.get("class") if isinstance(lk, dict) else None) in _SCORED_LOOKS]
    village_only = (latest.pixel_class or parcel.pixel_class) == "village_context"
    next_pick = next((p for p in (latest.picks or []) if isinstance(p, dict) and p.get("status") in ("due", "upcoming")), None)
    out.update({
        "as_of": latest.as_of.isoformat(),
        "season": latest.season,          # the crop season the pipeline monitored (console season filter)
        "season_year": latest.year,
        "stage": latest.stage,
        "das": latest.das,
        "crop_observed": latest.crop_observed,
        "health": None if village_only or not scored else scored[-1]["class"],
        "health_date": None if village_only or not scored else scored[-1].get("date"),
        "village_context": village_only,
        "last_clear_observation": latest.last_clear_observation.isoformat() if latest.last_clear_observation else None,
        "harvest_start": latest.harvest_start.isoformat() if latest.harvest_start else None,
        "harvest_end": latest.harvest_end.isoformat() if latest.harvest_end else None,
        "next_pick": next_pick,
    })
    return out


class AssignOrgIn(BaseModel):
    registered_by: str = Field(min_length=3, max_length=200)
    org_id: Optional[str] = Field(default=None, max_length=200)


@router.post("/assign-org")
def assign_org(body: AssignOrgIn, x_tenant: Optional[str] = Header(default=None),
               store=Depends(get_storage)) -> Dict[str, Any]:
    """Move every parcel a login registered into an organisation (Super Admin only: the console
    calls this when a user joins or leaves an organisation)."""
    if _SCOPE.get().restricted:
        raise HTTPException(status_code=403, detail="only an unrestricted caller may move parcels")
    moved = store.parcels.assign_org(_tenant(x_tenant), body.registered_by, body.org_id)
    return {"moved": moved, "org_id": body.org_id, "registered_by": body.registered_by}


@router.get("")
def list_parcels(status: Optional[str] = Query(None, pattern="^(active|pending_boundary|rejected|retired)$"),
                 village: Optional[str] = None, limit: int = Query(200, ge=1, le=1000),
                 summary: bool = Query(False, description="attach each farm's latest stage, health and risk windows"),
                 x_tenant: Optional[str] = Header(default=None),
                 store=Depends(get_storage)) -> Dict[str, Any]:
    """The tenant's parcels, newest first (operator console). With `summary=true`, each parcel
    also carries `summary` (latest stage, health, risk-window counts) for the farm list."""
    scope = _SCOPE.get()
    parcels = store.parcels.for_tenant(_tenant(x_tenant), status=status, village=village, limit=limit,
                                       org_id=scope.org, registered_by=scope.user)
    if any(not p.farm_code for p in parcels):
        from farm_monitoring.registry.farm_code import backfill_farm_codes

        backfill_farm_codes(store, _tenant(x_tenant))
        parcels = store.parcels.for_tenant(_tenant(x_tenant), status=status, village=village, limit=limit,
                                           org_id=scope.org, registered_by=scope.user)
    rows = []
    today = date.today()
    for p in parcels:
        row = _out(p)
        if summary:
            try:
                row["summary"] = _parcel_summary(store, p, today)
            except Exception as exc:  # noqa: BLE001 - one bad record must not blank the list
                logger.warning("summary for %s failed: %s", p.parcel_id, exc)
                row["summary"] = None
        rows.append(row)
    return {"parcels": rows, "count": len(parcels), "storage": store.backend}


@router.get("/{parcel_id}/rasters")
def list_parcel_rasters(parcel_id: str, product: Optional[str] = None,
                        x_tenant: Optional[str] = Header(default=None),
                        store=Depends(get_storage), blobs=Depends(get_blobs)) -> Dict[str, Any]:
    """Archived GeoTIFFs of the parcel, one per product and timestamp, with signed download URLs."""
    from farm_monitoring.archive import raster_listing

    _owned(store, parcel_id, _tenant(x_tenant))
    rows = raster_listing(store, blobs, parcel_id, product)
    return {"parcel_id": parcel_id, "rasters": rows, "count": len(rows), "blob_store": blobs.backend}


@router.get("/{parcel_id}/rasters/{raster_id}/file")
def download_parcel_raster(parcel_id: str, raster_id: str, x_tenant: Optional[str] = Header(default=None),
                           store=Depends(get_storage), blobs=Depends(get_blobs)) -> Response:
    """The GeoTIFF bytes, streamed through the API (local archive, or when a signed URL is not wanted)."""
    _owned(store, parcel_id, _tenant(x_tenant))
    raster = store.rasters.get(raster_id)
    if raster is None or raster.parcel_id != parcel_id:
        raise HTTPException(status_code=404, detail="raster not found")
    try:
        data = blobs.get(raster.blob_key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"raster unavailable: {exc}") from exc
    name = raster.blob_key.replace("/", "_")
    return Response(content=data, media_type=raster.content_type,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# Rendered previews kept in memory (small PNGs): stepping through dates on the map is instant.
_PREVIEWS: "OrderedDict[str, tuple[bytes, Any]]" = OrderedDict()
_PREVIEWS_MAX = 2000
_PREVIEWS_LOCK = threading.Lock()


def _preview_cache_put(key: str, png: bytes, bounds: Any) -> None:
    with _PREVIEWS_LOCK:
        _PREVIEWS[key] = (png, bounds)
        _PREVIEWS.move_to_end(key)
        while len(_PREVIEWS) > _PREVIEWS_MAX:
            _PREVIEWS.popitem(last=False)


def _png_response(png: bytes, bounds: Any) -> Response:
    import json

    # Archived rasters never change under the same id + checksum, so browsers may keep them a day.
    return Response(content=png, media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400", "X-Bounds": json.dumps(bounds)})


@router.get("/{parcel_id}/dashboard")
def parcel_dashboard(parcel_id: str, x_tenant: Optional[str] = Header(default=None),
                     store=Depends(get_storage)) -> Dict[str, Any]:
    """The farm page in one call: farm, latest state, this season's history, alerts, weather with
    its events, and the index of this season's images (no pixels, no signed URLs: fast)."""
    from fi_platform.storage import village_key

    from farm_monitoring import palettes
    from farm_monitoring.state_updater import weather_events

    parcel = _owned(store, parcel_id, _tenant(x_tenant))
    latest = store.states.latest(parcel_id)
    history, frames, legends, baseline = [], [], {}, None
    weather: Dict[str, Any] = {}
    if latest is not None:
        history = [s.model_dump(mode="json", exclude={"looks", "weather", "versions", "knowledge", "gap_fills"})
                   for s in store.states.history(parcel_id, latest.season, latest.year)]
        for r in store.rasters.for_parcel(parcel_id):
            if r.observed_on is None or r.season != latest.season or r.year != latest.year:
                continue
            if r.product not in legends and palettes.legend(r.product) is not None:
                legends[r.product] = palettes.legend(r.product)
            frames.append({"raster_id": r.raster_id, "product": r.product, "observed_on": r.observed_on.isoformat(),
                           "bounds": r.bounds or r.meta.get("preview_bounds"), "stats": r.meta.get("stats") or {},
                           "stage": r.stage, "sensor": r.sensor, "clear_fraction": r.clear_fraction,
                           # A cloud-filled image: its quality label and confidence for this farm.
                           "imputed": bool(r.meta.get("imputed")), "quality": r.meta.get("quality")})
        weather = dict(latest.weather or {})
        if weather.get("days"):
            weather["events"] = weather_events(weather["days"], latest.season)
        try:
            b = store.baselines.latest(village_key(parcel.lgd), latest.season, latest.year)
            baseline = b.model_dump(mode="json", include={"as_of", "parcel_count", "village_condition", "onset"}) if b else None
        except Exception:  # noqa: BLE001
            baseline = None
    alerts = [a.model_dump(mode="json") for a in store.alerts.for_parcel(parcel_id)]
    state = latest.model_dump(mode="json", exclude={"weather"}) if latest else None
    # The crop's stage calendar (expected stages by date) for the timeline and chart bands.
    from farm_monitoring.stage_schedule import safe_stage_schedule

    schedule = safe_stage_schedule(parcel, latest) if latest is not None else None
    return {"farm": _out(parcel), "state": state, "history": history, "alerts": alerts, "weather": weather,
            "frames": frames, "legends": legends, "village": baseline, "stage_schedule": schedule}


def _preview_asset(parcel_id: str, raster_id: str, kind: str, x_tenant: Optional[str], store, blobs) -> bytes:
    """The stored PNG preview or hover-value grid of a raster, rendering (and storing) it when it
    is missing or from an older rendering. Cached in memory per tenant, parcel and raster."""
    from farm_monitoring.archive import render_and_store_preview
    from farm_monitoring.preview import PREVIEW_VERSION

    # An entry is only cached after the tenant / parcel check below passed for it, so a hit
    # for the same tenant and parcel skips both database lookups (stepping dates stays instant).
    cache_key = f"{_tenant(x_tenant)}|{parcel_id}|{raster_id}|{kind}"
    hit = _PREVIEWS.get(cache_key)
    if hit is not None:
        return hit[0]
    parcel = _owned(store, parcel_id, _tenant(x_tenant))
    raster = store.rasters.get(raster_id)
    if raster is None or raster.parcel_id != parcel_id:
        raise HTTPException(status_code=404, detail="raster not found")
    meta_key = "preview_key" if kind == "png" else "values_key"
    stored = raster.meta.get(meta_key) if raster.meta.get("preview_version") == PREVIEW_VERSION else None
    if stored:
        try:
            body = blobs.get(stored)
            _preview_cache_put(cache_key, body, None)
            return body
        except Exception as exc:  # noqa: BLE001 - fall back to rendering from the GeoTIFF
            logger.warning("stored preview %s unavailable: %s", stored, exc)
    try:
        data = blobs.get(raster.blob_key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"raster unavailable: {exc}") from exc
    product = raster.product if raster.product != "other" else str(raster.meta.get("product_name") or "other")
    try:
        keys = render_and_store_preview(blobs, parcel, product, raster.blob_key, data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        store.rasters.put(raster.model_copy(update={"meta": {**raster.meta, **keys}}))
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not index preview for %s: %s", raster_id, exc)
    body = blobs.get(keys[meta_key])
    _preview_cache_put(cache_key, body, None)
    return body


@router.get("/{parcel_id}/rasters/{raster_id}/preview.png")
def preview_parcel_raster(parcel_id: str, raster_id: str, x_tenant: Optional[str] = Header(default=None),
                          store=Depends(get_storage), blobs=Depends(get_blobs)) -> Response:
    """The archived GeoTIFF as a smooth coloured PNG (index colour templates), cut to the farm
    boundary, in Web Mercator. Overlay it on the raster's bounds from the dashboard."""
    return _png_response(_preview_asset(parcel_id, raster_id, "png", x_tenant, store, blobs), None)


@router.get("/{parcel_id}/rasters/{raster_id}/values.json")
def preview_parcel_values(parcel_id: str, raster_id: str, x_tenant: Optional[str] = Header(default=None),
                          store=Depends(get_storage), blobs=Depends(get_blobs)) -> Response:
    """The raster's values on a coarse Web Mercator grid (null outside the farm or under cloud), for map hover."""
    body = _preview_asset(parcel_id, raster_id, "values", x_tenant, store, blobs)
    return Response(content=body, media_type="application/json",
                    headers={"Cache-Control": "private, max-age=86400"})


@router.get("/{parcel_id}/state")
def parcel_state(parcel_id: str, season: Optional[str] = None, year: Optional[int] = None,
                 x_tenant: Optional[str] = Header(default=None), store=Depends(get_storage)) -> Dict[str, Any]:
    """The latest ParcelSeasonState (WP7): crop, sowing window, stage, stress, harvest window."""
    _owned(store, parcel_id, _tenant(x_tenant))
    state = store.states.latest(parcel_id, season, year)
    if state is None:
        raise HTTPException(status_code=404, detail="no state yet: run the parcel state updater")
    return state.model_dump(mode="json")


@router.get("/{parcel_id}/timeseries")
def parcel_timeseries(parcel_id: str, season: Optional[str] = None, year: Optional[int] = None,
                      x_tenant: Optional[str] = Header(default=None), store=Depends(get_storage)) -> Dict[str, Any]:
    """Every stored state of the parcel, oldest first (one per as-of date)."""
    _owned(store, parcel_id, _tenant(x_tenant))
    rows = [s.model_dump(mode="json") for s in store.states.history(parcel_id, season, year)]
    return {"parcel_id": parcel_id, "states": rows, "count": len(rows)}


@router.get("/{parcel_id}/alerts")
def parcel_alerts(parcel_id: str, active_on: Optional[date] = None, x_tenant: Optional[str] = Header(default=None),
                  store=Depends(get_storage)) -> Dict[str, Any]:
    """Pest / disease risk windows for the parcel (weather x crop stage). Risk windows, never detections."""
    _owned(store, parcel_id, _tenant(x_tenant))
    rows = [a.model_dump(mode="json") for a in store.alerts.for_parcel(parcel_id, active_on)]
    return {"parcel_id": parcel_id, "alerts": rows, "count": len(rows),
            "note": "Weather and crop stage favour these; they are risk windows, not detections."}


villages_router = APIRouter(prefix="/v1/villages", tags=["farm monitoring"])


@villages_router.get("/baseline")
def village_baseline_by_name(state: Optional[str] = None, district: Optional[str] = None,
                             village: Optional[str] = None, village_code: Optional[str] = None,
                             season: Optional[str] = None, year: Optional[int] = None,
                             as_of: Optional[date] = None, store=Depends(get_storage)) -> Dict[str, Any]:
    """The village baseline by LGD code or by state / district / village names."""
    from fi_platform.storage import village_key

    key = village_key({"state": state, "district": district, "village": village, "village_code": village_code})
    return village_baseline(key, season, year, as_of, store)


@villages_router.get("/{key}/baseline")
def village_baseline(key: str, season: Optional[str] = None, year: Optional[int] = None,
                     as_of: Optional[date] = None, store=Depends(get_storage)) -> Dict[str, Any]:
    """WP6: the village's season context (curve vs 2019-2025 normal, onset, cohort). Latest on or before as_of."""
    baseline = store.baselines.latest(key, season, year, on_or_before=as_of)
    if baseline is None:
        raise HTTPException(status_code=404, detail="no baseline for this village yet: run the parcel state updater")
    return baseline.model_dump(mode="json")


class RunIn(BaseModel):
    as_of: Optional[date] = None                       # default: today
    season: Optional[str] = Field(default=None, pattern="^(kharif|rabi)$")
    parcel_ids: Optional[list[str]] = None
    village: Optional[str] = None
    quick: bool = False


status_router = APIRouter(prefix="/v1/farm-monitoring", tags=["farm monitoring"], dependencies=[Depends(_read_scope)])


# Runs started through this API, in this process: progress for the console. A restart
# forgets them; the results themselves (states, alerts, rasters) are stored and survive.
_RUNS: Dict[str, Dict[str, Any]] = {}
_RUNS_LOCK = threading.Lock()
_RUNS_KEPT = 200


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _run_update(run_id: str, **changes: Any) -> None:
    with _RUNS_LOCK:
        if run_id in _RUNS:
            _RUNS[run_id].update(changes)


def _execute_run(run_id: str, store, parcels, **kwargs) -> None:
    from farm_monitoring.state_updater import update_parcels

    _run_update(run_id, status="running", message="Starting")
    try:
        report = update_parcels(store, parcels, run_id=run_id,
                                progress=lambda m: _run_update(run_id, message=str(m)[:300]), **kwargs)
        out = report.to_dict()
        skipped = [p for p in out["parcels"] if p.get("skipped")]
        failed = bool(skipped) and len(skipped) == len(out["parcels"])
        _run_update(run_id, status="failed" if failed else "done", report=out, finished_at=_now(),
                    message=("; ".join(sorted({p["skipped"] for p in skipped}))[:500] if failed else "Finished"))
    except Exception as exc:  # noqa: BLE001 - the console must learn that the run died
        logger.exception("farm monitoring run %s failed", run_id)
        _run_update(run_id, status="failed", message=str(exc)[:500], finished_at=_now())


@status_router.post("/runs", status_code=202)
def start_run(body: RunIn, background_tasks: BackgroundTasks, x_tenant: Optional[str] = Header(default=None),
              store=Depends(get_storage)) -> Dict[str, Any]:
    """Update parcel state (and the GeoTIFF archive) in the background; follow it with GET /runs/{run_id}.

    Each parcel is monitored from its sowing up to its declared harvest (plus a short
    grace): a run asked for after the harvest is answered as of the end of the season.
    """
    from farm_monitoring.state_updater import select_parcels

    tenant = _tenant(x_tenant)
    parcels = [p for p in select_parcels(store, tenant=tenant, parcel_ids=body.parcel_ids, village=body.village)
               if _visible(p)]
    if not parcels:
        raise HTTPException(status_code=404, detail="no matching parcels")
    as_of = body.as_of or date.today()
    run_id = f"fmrun_{as_of.isoformat()}_{uuid.uuid4().hex[:6]}"
    with _RUNS_LOCK:
        _RUNS[run_id] = {"run_id": run_id, "tenant": tenant, "status": "queued", "as_of": as_of.isoformat(),
                         "parcels": [p.parcel_id for p in parcels], "message": "Queued",
                         "started_at": _now(), "finished_at": None}
        for old in list(_RUNS)[:-_RUNS_KEPT]:
            _RUNS.pop(old, None)
    background_tasks.add_task(_execute_run, run_id, store, parcels, as_of=as_of, season=body.season,
                              village_normal=not body.quick)
    return {"run_id": run_id, "as_of": as_of.isoformat(), "parcels": [p.parcel_id for p in parcels]}


def _public(run: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in run.items() if k != "tenant"}


@status_router.get("/runs/{run_id}")
def run_status(run_id: str, x_tenant: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    """Progress of a run started through this API (queued, running, done, failed)."""
    with _RUNS_LOCK:
        run = dict(_RUNS.get(run_id) or {})
    if not run or run.get("tenant") != _tenant(x_tenant):
        raise HTTPException(status_code=404, detail="run not found (it ended before a restart, or never started)")
    return _public(run)


@status_router.get("/runs")
def latest_run(parcel_id: str = Query(..., min_length=3, max_length=80),
               x_tenant: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    """The newest run started here that covers the parcel, or {"run": null}."""
    tenant = _tenant(x_tenant)
    with _RUNS_LOCK:
        runs = [dict(r) for r in _RUNS.values() if r.get("tenant") == tenant and parcel_id in r.get("parcels", [])]
    return {"run": _public(runs[-1]) if runs else None}


@status_router.get("/crops")
def crop_catalog() -> Dict[str, Any]:
    """Crops the Knowledge Library has packs for, with the local names a search can match."""
    import yaml

    try:
        from fi_core.knowledge import default_library
        from fi_knowledge import DATA_DIR

        names = default_library().crops()
        aliases = yaml.safe_load((DATA_DIR / "aliases.yaml").read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"knowledge library unavailable: {exc}") from exc
    crops = [{"name": c, "aliases": [str(a) for a in (aliases.get(c) or [])]}
             for c in names if c.lower() not in ("others", "other", "unknown")]
    return {"crops": crops, "count": len(crops)}


@status_router.get("/storage")
def storage_status() -> Dict[str, Any]:
    """Which backends Farm Monitoring is using. Names only; never a URL, key or password."""
    from fi_platform.blobs import supabase_configured
    from fi_platform.storage import resolve_backend

    try:
        records = resolve_backend()
    except RuntimeError as exc:
        records = f"unconfigured: {exc}"
    import os

    return {
        "records": records,                                   # supabase | mongo | memory
        "rasters": "supabase" if supabase_configured() else "local",
        "bucket": (os.environ.get("STORAGE_BUCKET") or "").strip() or None,
        "supabase_database": bool((os.environ.get("DATABASE_URL") or "").strip()),
        "supabase_storage": supabase_configured(),
    }


routes = APIRouter()
routes.include_router(router)
routes.include_router(status_router)
routes.include_router(villages_router)
