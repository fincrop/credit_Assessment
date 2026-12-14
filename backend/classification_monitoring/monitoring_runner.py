"""Background job for one present-season monitoring run."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

COLLECTION = "monitoring_jobs"


def _monitoring_package() -> None:
    from monitoring_package import ensure_importable

    ensure_importable()


def _stamp(jobs_col: Any, job_id: str, **fields: Any) -> None:
    from bson.objectid import ObjectId

    fields["updated_at"] = datetime.now(timezone.utc)
    jobs_col.update_one({"_id": ObjectId(job_id)}, {"$set": fields})


def process_monitoring_job(jobs_col: Any, job_id: str) -> None:
    """Score one field. Progress is written onto the job row Next.js inserted."""
    from bson.objectid import ObjectId

    _monitoring_package()
    job = jobs_col.find_one({"_id": ObjectId(job_id)})
    if not job:
        logger.error("monitoring job %s disappeared before it started", job_id)
        return
    if job.get("stage") in ("complete", "failed"):
        return

    import time

    import cache_sync

    started = time.time()
    try:
        _stamp(
            jobs_col, job_id,
            stage="observing", percent=15,
            message="Pulling Sentinel-2, Sentinel-1, Landsat and buffer weather.",
            started_at=job.get("started_at") or datetime.now(timezone.utc),
            error=None,
        )
        inputs = job.get("inputs") or {}
        fields = _fields_from_job(jobs_col, job)
        if not fields:
            raise ValueError("The job has no field boundary.")

        # One engine: the raster engine (the point engine was retired in P4, Dec 2026).
        document = _score_raster(jobs_col, job_id, inputs, fields)
        document["job_id"] = job_id
        # The parcel store wants each zone's geometry and record; the job
        # document keeps them once (fields / records) to stay small.
        geom = {str((f.get("properties") or {}).get("field_id")): f.get("geometry")
                for f in (document.get("fields") or {}).get("features") or []}
        rec = {str(r.get("field_id")): r for r in document.get("records") or []}
        _store_parcels(jobs_col, job_id, {
            "lineage": document.get("lineage") or {}, "season": document.get("season"),
            "as_of": document.get("as_of"), "crop": document.get("crop"),
            "zones": [{**z, "geometry": geom.get(str(z.get("source_field_id"))),
                       "record": rec.get(str(z.get("source_field_id")))}
                      for z in document.get("zones") or []],
        }, None)

        document = _fit_document(document)
        _stamp(jobs_col, job_id, stage="publishing", percent=90, message="Writing the farm document and map.")
        # A server's disk is wiped on restart: keep the maps and the new cache files in the bucket.
        if document.get("raster_dir"):
            document["raster_store"] = cache_sync.push_outputs(Path(document["raster_dir"]), job_id)
        cache_sync.push_changed(started)
        _stamp(
            jobs_col, job_id,
            stage="complete", percent=100, message="Complete",
            result=document,
            finished_at=datetime.now(timezone.utc),
            error=None,
        )
    except Exception as exc:
        logger.exception("monitoring job %s failed", job_id)
        _stamp(
            jobs_col, job_id,
            stage="failed", percent=None, error=str(exc)[:500],
            message="Monitoring failed.",
            finished_at=datetime.now(timezone.utc),
        )


def _store_parcels(jobs_col: Any, job_id: str, document: dict, _parent_geometry: Any) -> None:
    """One slim row per parcel, for a later query by village and crop.

    The field polygon is stored once. The full zone, the village outline, and
    the phenology series are not copied onto every row: that second copy is
    what filled the cluster. Those stay on the monitoring job and in the
    local monitoring file. `parent_geometry` is accepted so existing callers
    keep working; it is not written.
    """
    lineage = document.get("lineage") or {}
    rows = []
    now = datetime.now(timezone.utc)
    for zone in document.get("zones") or []:
        if zone.get("kind") == "non_crop":
            continue
        sowing = zone.get("sowing") or {}
        harvest = zone.get("harvest") or {}
        yld = zone.get("yield") or {}
        latest = None
        for item in reversed(zone.get("intervals") or []):
            stress = (item.get("stress") or {}).get("type")
            if stress:
                latest = stress
                break
        rows.append({
            "job_id": job_id,
            "parcel_id": zone.get("zone_id"),
            "cluster_id": lineage.get("cluster_id"),
            "village": lineage.get("village"),
            "classification_job_id": lineage.get("classification_job_id"),
            "source_field_id": zone.get("source_field_id") or lineage.get("source_field_id"),
            "crop": zone.get("crop") or document.get("crop"),
            "season": document.get("season"),
            "as_of": document.get("as_of"),
            "split_reason": zone.get("split_reason"),
            "sowing_date": sowing.get("date"),
            "harvest_date": harvest.get("date"),
            "harvest_observed": harvest.get("observed"),
            "yield_t_ha": yld.get("t_ha"),
            "stress": latest,
            "geometry": zone.get("geometry"),
            "updated_at": now,
        })
    collection = jobs_col.database["monitoring_parcels"]
    collection.delete_many({"job_id": job_id})
    if rows:
        collection.insert_many(rows)


def _fields_from_job(jobs_col: Any, job: dict) -> list[dict]:
    """Classified fields by id, or the one boundary drawn on the page."""
    inputs = job.get("inputs") or {}
    field_ids = inputs.get("field_ids")
    class_id = _text(inputs.get("classification_job_id"))
    if class_id and isinstance(field_ids, list) and field_ids:
        from bson.objectid import ObjectId

        doc = jobs_col.database["classification_jobs"].find_one({"_id": ObjectId(class_id)})
        if not doc:
            raise ValueError("The classification run was not found.")
        features = (((doc.get("result") or {}).get("fields") or {}).get("features")) or []
        wanted = {str(item) for item in field_ids}
        # No crop to monitor: the classifier did not name one, or named one the
        # user did not request ("Not requested"), or saw too little.
        skip = {"", "Unclassified", "Abstained", "Fallow", "Non-agricultural", "Water",
                "Not requested", "Others", "Insufficient data"}
        found = []
        for feature in features:
            props = feature.get("properties") or {}
            fid = str(props.get("field_id") or "")
            crop = str(props.get("crop") or "")
            if fid not in wanted or crop in skip or not feature.get("geometry"):
                continue
            # The classifier's real probability, not a renormalised 1.0 (older
            # results stored 1.0 for every field when one crop was requested).
            conf = props.get("p_top1", props.get("confidence"))
            found.append({
                "field_id": fid,
                "crop": crop,
                "confidence": float(conf if conf is not None else inputs.get("confidence") or 0.8),
                "geometry": feature["geometry"],
                "area_ha": props.get("area_ha"),
                "name": f"{crop} {fid}",
                "classification": {
                    k: props.get(k) for k in (
                        "status", "model_top_crop", "top2_crop", "p_top1", "p_top2",
                        "margin", "cycle_complete", "cycle_peak",
                    ) if props.get(k) is not None
                },
            })
        if not found:
            raise ValueError("None of the selected fields are on that classification.")
        return found

    areas = job.get("areas") or []
    boundary = (areas[0] or {}).get("boundary") if areas else None
    crop = str(inputs.get("crop") or "").strip()
    if not boundary:
        return []
    if not crop:
        raise ValueError("A crop name is required.")
    area = areas[0]
    return [{
        "field_id": str(inputs.get("source_field_id") or area.get("aoi_id") or "field"),
        "crop": crop,
        "confidence": float(inputs.get("confidence") or 0.8),
        "geometry": boundary,
        "area_ha": area.get("area_ha"),
        "name": str(inputs.get("name") or area.get("name") or crop),
    }]


MAX_RESULT_BYTES = 14_000_000      # Mongo caps a document at 16 MB


def _fit_document(document: dict) -> dict:
    """Keep the job result under Mongo's document limit.

    Per-look stress intervals are the first thing to leave the job document
    when a large village would overflow it. The local monitoring file keeps
    them. The document says when it was trimmed.
    """
    import json

    size = len(json.dumps(document, default=str))
    if size <= MAX_RESULT_BYTES:
        return document
    for zone in document.get("zones") or []:
        zone.pop("intervals", None)
    document["trimmed"] = {
        "reason": f"result was {size / 1e6:.1f} MB; per-look intervals omitted. The local monitoring file keeps them",
    }
    if len(json.dumps(document, default=str)) > MAX_RESULT_BYTES:
        for r in document.get("records") or []:
            if isinstance(r.get("boundary_check"), dict):
                r["boundary_check"].pop("suggested_geometry", None)
        document["trimmed"]["reason"] += "; suggested boundary lines omitted (statuses kept)"
    return document


def raster_root() -> Path:
    import os

    root = os.environ.get("MONITORING_RASTER_ROOT")
    if root:
        return Path(root)
    from monitoring_package import monitoring_root

    return monitoring_root() / "outputs"


def resolve_raster_dir(job_id: str, result: Optional[dict]) -> Optional[Path]:
    """The job's map products on this machine, restored from the bucket when the disk lost them.

    ``raster_dir`` is the folder the job wrote to; after a server restart (or for a
    job that ran on another machine) it is gone or not valid here, so the products
    are put back under this machine's raster root from ``raster_store``.
    """
    result = result or {}
    recorded = result.get("raster_dir")
    if recorded and Path(recorded).is_dir():
        return Path(recorded)
    local = raster_root() / str(job_id)
    if (local / "products.json").is_file():
        return local
    prefix = result.get("raster_store")
    if prefix:
        import cache_sync

        if cache_sync.restore_dir(prefix, local) and local.is_dir():
            return local
    return None


def district_yields_table() -> Path:
    """The official district-yield table: DISTRICT_YIELDS_PATH, else the shipped template."""
    import os

    path = os.environ.get("DISTRICT_YIELDS_PATH")
    if path:
        return Path(path)
    from monitoring_package import evaluation_root

    return evaluation_root() / "reference" / "district_yields.csv"


def _district_rows(inputs: dict, crops: list[str]) -> list[dict]:
    """Official district yields: rows of the reference table for the job's own district
    (and state, when both give one), else the single figure typed on the job (treated as
    one year, so the band uses the default spread). A job with no district never takes
    table rows - they belong to some other place."""
    import csv

    rows: list[dict] = []
    table = district_yields_table()
    district = str(inputs.get("district") or "").strip().lower()
    state = str(inputs.get("state") or "").strip().lower()
    if district and table.exists():
        with table.open(newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if not r.get("yield_t_ha"):
                    continue
                if str(r.get("district") or "").strip().lower() != district:
                    continue
                row_state = str(r.get("state") or "").strip().lower()
                if state and row_state and row_state != state:
                    continue
                rows.append({"crop": r.get("crop"), "year": int(r.get("year") or 0),
                             "yield_t_ha": float(r["yield_t_ha"]), "source": r.get("source") or "official"})
    typed = _float(inputs.get("district_yield_t_ha"))
    if typed and not rows and len(crops) == 1:
        rows.append({"crop": crops[0], "year": 0, "yield_t_ha": typed,
                     "source": "entered on the monitoring request"})
    return rows


NATIONAL_KNOWLEDGE = "national"   # engine zone_id: location unknown, national knowledge only


def _knowledge_zone(inputs: dict) -> tuple[Optional[str], dict, str]:
    """(zone_id, location, how) for the job's Knowledge Library lookup.

    Any location works without configuration: the job's state / district /
    taluka go to the engine, which answers from the most specific knowledge
    the library has (national -> state -> zone -> taluka). A place with no
    pack of its own gets national + generic knowledge; a job with no location
    at all gets national knowledge -- never another region's values.
    An explicit, known ``zone_id`` on the job wins.
    """
    location = {k: _text(inputs.get(k)) for k in ("state", "district", "taluka")}
    location = {k: v for k, v in location.items() if v}
    try:
        from fi_core.knowledge import default_library
        zones = default_library().zones
    except Exception:  # noqa: BLE001  (fi_core not installed in this image yet: WP2)
        return None, location, "unavailable:fi_core_not_installed"
    explicit = _text(inputs.get("zone_id"))
    if explicit:
        if explicit in zones.by_id:
            return explicit, location, "zone_id"
        logger.warning("monitoring job names unknown knowledge zone %r; ignoring it", explicit)
    if not location:
        return NATIONAL_KNOWLEDGE, {}, "national:no_location"
    loc = zones.locate(**location)
    if loc.zone_id:
        return loc.zone_id, location, loc.matched_by
    return None, location, ("state" if loc.matched_by == "state" else "national") + ":no_local_pack"


def _score_raster(jobs_col: Any, job_id: str, inputs: dict, fields: list[dict]) -> dict:
    """Village raster engine (accuracy plan Track C)."""
    from datetime import date as date_cls

    from src.raster import engine

    as_of = _day(inputs.get("as_of")) or date_cls.today()
    season = str(inputs.get("season") or "kharif")
    year = as_of.year if season != "rabi" or as_of.month >= 9 else as_of.year - 1
    records: dict = {}
    hint = _day(inputs.get("sowing_date"))
    if hint and len(fields) == 1 and str(inputs.get("sowing_source") or "provided") == "provided":
        records[str(fields[0]["field_id"])] = hint
    out_dir = raster_root() / job_id
    zone_id, location, zone_source = _knowledge_zone(inputs)
    req = engine.VillageRequest(
        fields=fields, year=year, as_of=as_of, season=season, out_dir=out_dir,
        district_yields=_district_rows(inputs, sorted({f["crop"] for f in fields})),
        sowing_records=records, name=str(inputs.get("name") or "Monitoring"),
        village_normal=True,
        soil_map=True, drought_panel=True,     # P5: village soil water capacity and drought panel
        boundary_check=True,                   # P7 (S18): pixel-level boundary check per field
        lineage={
            "cluster_id": _text(inputs.get("cluster_id")),
            "village": _text(inputs.get("village")),
            "classification_job_id": _text(inputs.get("classification_job_id")),
            "knowledge_zone_source": zone_source,
        },
        zone_id=zone_id, location=location,
    )
    steps = iter(range(20, 90, 7))

    def progress(message: str) -> None:
        _stamp(jobs_col, job_id, stage="analysing" if "Sentinel" not in message else "observing",
               percent=next(steps, 88), message=message)

    document = _jsonable(engine.run(req, progress=progress))
    document["raster_dir"] = str(out_dir)
    # A village job can hold thousands of fields: keep each field's boundary status, shares and
    # suggested line, not the per-pixel group shapes (those are for the parcel page).
    for r in document.get("records") or []:
        if isinstance(r.get("boundary_check"), dict):
            r["boundary_check"].pop("groups", None)
    return document


def _text(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return text or None


def _day(value: Any):
    if not value:
        return None
    text = str(value).strip()[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _jsonable(value: Any) -> Any:
    """Mongo cannot store numpy scalars. Plain Python values pass through."""
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    from datetime import date as _date
    if isinstance(value, _date) and not isinstance(value, datetime):
        return value.isoformat()
    item = getattr(value, "item", None)
    if callable(item) and type(value).__module__.startswith("numpy"):
        try:
            return item()
        except Exception:
            return value
    return value


def _float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
