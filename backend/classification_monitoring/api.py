"""Classification and Monitoring routes.

    POST /v1/jobs/classify                         area-wide crop classification (job row from Next.js)
    GET  /v1/jobs/classify/{job_id}
    GET  /v1/jobs/classify/{job_id}/download
    POST /v1/jobs/monitor                          present-season monitoring (drawn or classified fields)
    GET  /v1/jobs/monitor/{job_id}/download
    GET  /v1/jobs/monitor/{job_id}/raster/{path}
    POST /v1/monitor                               synchronous single-field monitoring
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from bson.objectid import ObjectId
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field

import service_runtime as rt
from service_runtime import verify_service_key

router = APIRouter(tags=["classification and monitoring"])


def _classification_jobs_col() -> Optional[Any]:
    """The `classification_jobs` collection, or None when Mongo is down.

    Separate from "jobs" (credit): classification jobs have their own stage
    vocabulary and ownership rule, and sharing a collection would make every
    reader branch on a discriminator.
    """
    return rt.collection("classification_jobs")


def _monitoring_jobs_col() -> Optional[Any]:
    """Present-season monitoring jobs. Separate from classification and credit jobs."""
    return rt.collection("monitoring_jobs")


class JobClassifyRequest(BaseModel):
    """Area-classification enqueue body (matches Next.js `/api/classification/enqueue`).

    `job_id` is supplied by the caller: the Next.js route inserts the row so the
    browser has an id to poll before this service is even reached, and a second
    insert here would orphan the first.
    """

    job_id: str = Field(..., min_length=1)
    areas: List[Dict[str, Any]] = Field(..., min_length=1)
    inputs: Dict[str, Any] = Field(default_factory=dict)


class JobMonitorRequest(BaseModel):
    job_id: str = Field(..., min_length=1)
    areas: List[Dict[str, Any]] = Field(default_factory=list)
    inputs: Dict[str, Any] = Field(default_factory=dict)


class MonitorRequestBody(BaseModel):
    """One classified parcel. Geometry is GeoJSON (Polygon or MultiPolygon)."""

    geometry: Dict[str, Any]
    crop: str = Field(..., min_length=1)
    confidence: float = Field(0.8, ge=0.0, le=1.0)
    season: Optional[str] = None
    ecoregion: Optional[str] = None
    as_of: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    sowing_date: Optional[str] = None
    sowing_source: str = "provided"
    district_yield_t_ha: Optional[float] = None
    peer_integrals: Optional[List[float]] = None


@router.post("/v1/jobs/classify")
async def enqueue_classify_job(
    body: JobClassifyRequest,
    background_tasks: BackgroundTasks,
    _: None = Depends(verify_service_key),
) -> Dict[str, Any]:
    """
    Start an area-wide crop classification for a job row Next.js already wrote.

    Runs in this process via BackgroundTasks, the same shape as
    /v1/jobs/assess: a classification is minutes of GEE round-trips, so the
    request returns immediately and the browser polls the job document.
    """
    if rt.mongo() is None:
        raise HTTPException(
            status_code=503,
            detail="MongoDB not available (set MONGODB_URI)",
        )
    col = _classification_jobs_col()
    if col is None:
        raise HTTPException(status_code=503, detail="classification_jobs collection unavailable")

    from classification_monitoring.classification_runner import process_classification_job

    # Areas and inputs come from the caller rather than the stored row so a
    # retry can adjust them without another insert; the row is the record of
    # what ran, so it is updated to match.
    try:
        col.update_one(
            {"_id": ObjectId(body.job_id)},
            {"$set": {"areas": body.areas, "inputs": body.inputs,
                      "stage": "queued", "error": None,
                      "updated_at": datetime.now(timezone.utc)}},
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid job_id: {exc}") from exc

    background_tasks.add_task(process_classification_job, col, body.job_id)
    return {"success": True, "job_id": body.job_id, "stage": "queued"}


@router.get("/v1/jobs/classify/{job_id}")
async def get_classify_job(
    job_id: str,
    _: None = Depends(verify_service_key),
) -> Dict[str, Any]:
    """Job state. Next.js reads Mongo directly for the UI poll; this exists for
    service-to-service checks and for debugging a stuck run."""
    col = _classification_jobs_col()
    if col is None:
        raise HTTPException(status_code=503, detail="classification_jobs collection unavailable")
    try:
        doc = col.find_one({"_id": ObjectId(job_id)})
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid job_id: {exc}") from exc
    if doc is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job_id": job_id,
        "stage": doc.get("stage"),
        "percent": doc.get("percent"),
        "message": doc.get("message"),
        "checks": doc.get("checks") or [],
        "error": doc.get("error"),
        "has_result": doc.get("result") is not None,
    }


@router.get("/v1/jobs/classify/{job_id}/download")
async def download_classify_product(
    job_id: str,
    format: str = "geojson",
    _: None = Depends(verify_service_key),
) -> Any:
    """
    Render a completed classification into a downloadable product.

    GeoJSON and CSV are served here for completeness, but the browser builds
    both from the result it already holds -- see the frontend DownloadPanel --
    so the common case does not depend on this service being up.
    """
    from fastapi.responses import JSONResponse, Response

    col = _classification_jobs_col()
    if col is None:
        raise HTTPException(status_code=503, detail="classification_jobs collection unavailable")
    try:
        doc = col.find_one({"_id": ObjectId(job_id)})
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid job_id: {exc}") from exc
    if doc is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if doc.get("stage") != "complete" or not doc.get("result"):
        raise HTTPException(status_code=409, detail="Job is not complete")

    result = dict(doc["result"])
    region = str((doc.get("inputs") or {}).get("region_name") or "").strip()
    if region:
        result["aoi_name"] = region
    fmt = (format or "geojson").lower()

    if fmt == "geojson":
        fields = dict(result.get("fields") or {})
        if region:
            fields["name"] = region
        return JSONResponse(fields)

    if fmt == "csv":
        from classification_monitoring.classification_export import result_to_csv
        return Response(
            content=result_to_csv(result),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{job_id}.csv"'},
        )

    if fmt == "shapefile":
        from classification_monitoring.classification_export import result_to_shapefile_zip
        try:
            blob = result_to_shapefile_zip(result)
        except ImportError as exc:
            raise HTTPException(
                status_code=501,
                detail=f"Shapefile export needs geopandas on the service: {exc}",
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(
            content=blob,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{job_id}.zip"'},
        )

    if fmt == "geotiff":
        # Burned from the field polygons at 10 m — this pipeline never keeps a
        # per-pixel model raster, so the classified raster *is* the vector layer
        # sampled onto the Sentinel-2 grid. See classification_export.
        from classification_monitoring.classification_export import result_to_geotiff
        try:
            blob = result_to_geotiff(result)
        except ImportError as exc:
            raise HTTPException(
                status_code=501,
                detail=f"GeoTIFF export needs rasterio on the service: {exc}",
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(
            content=blob,
            media_type="image/tiff",
            headers={"Content-Disposition": f'attachment; filename="{job_id}.tif"'},
        )

    if fmt == "png":
        from classification_monitoring.classification_export import result_to_png
        try:
            blob = result_to_png(result)
        except ImportError as exc:
            raise HTTPException(
                status_code=501,
                detail=f"PNG export needs Pillow on the service: {exc}",
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(
            content=blob,
            media_type="image/png",
            headers={"Content-Disposition": f'attachment; filename="{job_id}.png"'},
        )

    raise HTTPException(status_code=400, detail=f"Unknown format '{format}'")


@router.post("/v1/jobs/monitor")
async def enqueue_monitor_job(
    body: JobMonitorRequest,
    background_tasks: BackgroundTasks,
    _: None = Depends(verify_service_key),
) -> Dict[str, Any]:
    """Start present-season monitoring for a job row Next.js already wrote."""
    if rt.mongo() is None:
        raise HTTPException(status_code=503, detail="MongoDB not available (set MONGODB_URI)")
    col = _monitoring_jobs_col()
    if col is None:
        raise HTTPException(status_code=503, detail="monitoring_jobs collection unavailable")

    from classification_monitoring.monitoring_runner import process_monitoring_job

    try:
        col.update_one(
            {"_id": ObjectId(body.job_id)},
            {"$set": {
                "areas": body.areas,
                "inputs": body.inputs,
                "stage": "queued",
                "error": None,
                "updated_at": datetime.now(timezone.utc),
            }},
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid job_id: {exc}") from exc

    background_tasks.add_task(process_monitoring_job, col, body.job_id)
    return {"success": True, "job_id": body.job_id, "stage": "queued"}


@router.get("/v1/jobs/monitor/{job_id}/download")
async def download_monitor_product(
    job_id: str,
    format: str = "png",
    field_id: Optional[str] = None,
    _: None = Depends(verify_service_key),
) -> Any:
    """Shapefile, GeoTIFF, PNG, or the analytical CSV for a finished monitoring job."""
    from fastapi.responses import Response

    col = _monitoring_jobs_col()
    if col is None:
        raise HTTPException(status_code=503, detail="monitoring_jobs collection unavailable")
    try:
        doc = col.find_one({"_id": ObjectId(job_id)})
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid job_id: {exc}") from exc
    if doc is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if doc.get("stage") != "complete" or not doc.get("result"):
        raise HTTPException(status_code=409, detail="Job is not complete")

    result = doc["result"]
    fmt = (format or "").lower()
    try:
        if fmt == "report":
            if not field_id:
                raise HTTPException(status_code=400, detail="field_id is required for a report card")
            from classification_monitoring.monitoring_export import monitoring_report_card
            from classification_monitoring.monitoring_runner import resolve_raster_dir

            folder = resolve_raster_dir(job_id, result)
            body = monitoring_report_card(result, field_id, str(folder) if folder else None)
            media, filename = "image/png", f"{job_id}_field_{field_id}.png"
        elif fmt == "csv":
            from classification_monitoring.monitoring_export import monitoring_csv
            body = monitoring_csv(result).encode("utf-8")
            media, filename = "text/csv", f"{job_id}.csv"
        elif fmt in ("shapefile", "shp", "zip"):
            from classification_monitoring.monitoring_export import monitoring_shapefile_zip
            body = monitoring_shapefile_zip(result)
            media, filename = "application/zip", f"{job_id}.zip"
        elif fmt in ("geotiff", "tif", "tiff"):
            from classification_monitoring.monitoring_export import monitoring_geotiff
            body = monitoring_geotiff(result)
            media, filename = "image/tiff", f"{job_id}.tif"
        elif fmt == "png":
            from classification_monitoring.monitoring_export import monitoring_png
            body = monitoring_png(result)
            media, filename = "image/png", f"{job_id}.png"
        else:
            raise HTTPException(status_code=400, detail=f"Unknown format '{format}'")
    except ImportError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


_RASTER_MEDIA = {".png": "image/png", ".tif": "image/tiff", ".json": "application/json"}


@router.get("/v1/jobs/monitor/{job_id}/raster/{path:path}")
async def monitor_raster_file(
    job_id: str,
    path: str,
    _: None = Depends(verify_service_key),
) -> Any:
    """A raster product (COG, PNG overlay or products.json) of a finished raster-engine job.

    Only files inside that job's own raster directory are served.
    """
    from pathlib import Path

    from fastapi.responses import FileResponse

    col = _monitoring_jobs_col()
    if col is None:
        raise HTTPException(status_code=503, detail="monitoring_jobs collection unavailable")
    try:
        doc = col.find_one({"_id": ObjectId(job_id)},
                           {"result.raster_dir": 1, "result.raster_store": 1, "stage": 1})
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid job_id: {exc}") from exc
    from classification_monitoring.monitoring_runner import resolve_raster_dir

    result = (doc or {}).get("result") or {}
    folder = resolve_raster_dir(job_id, result) if doc and (result.get("raster_dir") or result.get("raster_store")) else None
    if folder is None:
        raise HTTPException(status_code=404, detail="No raster products for this job")
    root = folder.resolve()
    target = (root / path).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    media = _RASTER_MEDIA.get(target.suffix.lower())
    if media is None:
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(str(target), media_type=media)


def _parse_monitor_day(text: Optional[str]):
    if not text:
        return None
    return datetime.strptime(text[:10], "%Y-%m-%d").date()


@router.post("/v1/monitor")
def run_monitor(
    body: MonitorRequestBody,
    _: None = Depends(verify_service_key),
) -> Dict[str, Any]:
    """
    Present-season monitoring for one classified field.

    The browser (or a worker) sends the parcel, the crop, and the confidence.
    The pipeline pulls Sentinel-2, Sentinel-1, Landsat, and buffer weather from
    Earth Engine and returns the farm document. This call blocks for the
    satellite round-trip; it does not write a job row.
    """
    from monitoring_package import ensure_importable

    ensure_importable()
    try:
        from src.models import MonitorRequest
        from src.observe import MonitorFetchError
        from src.pipeline import run_monitoring
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"monitoring package unavailable: {exc}") from exc

    geometry = body.geometry
    if geometry.get("type") == "Feature":
        geometry = geometry.get("geometry") or geometry
    elif geometry.get("type") == "FeatureCollection":
        features = geometry.get("features") or []
        if not features:
            raise HTTPException(status_code=400, detail="FeatureCollection has no features")
        geometry = features[0].get("geometry")

    request = MonitorRequest(
        crop=body.crop,
        geometry=geometry,
        confidence=body.confidence,
        season=body.season,
        ecoregion=body.ecoregion,
        as_of=_parse_monitor_day(body.as_of),
        start=_parse_monitor_day(body.start),
        end=_parse_monitor_day(body.end),
        sowing_hint=_parse_monitor_day(body.sowing_date),
        sowing_hint_source=body.sowing_source or "provided",
        district_yield_t_ha=body.district_yield_t_ha,
        peer_integrals=body.peer_integrals,
    )
    try:
        document = run_monitoring(request)
    except MonitorFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"success": True, "monitor": document}
