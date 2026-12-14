"""Mongo backend for the storage interface. The only module in fi_platform that knows pymongo.

Documents are the models' JSON form with ``_id`` set to the string ID, so a later
PostGIS adapter can load them row for row.
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

from .collection import DuplicateId, Sort, check_filter, project

COLLECTIONS = {
    "parcels": "parcels",
    "states": "parcel_state",
    "observations": "parcel_observations",
    "alerts": "alerts",
    "ground_truth": "ground_truth",
    "rasters": "parcel_rasters",
    "baselines": "village_baselines",
    "esg_projects": "esg_projects",
    "esg_evidence": "esg_evidence",
    "webhooks": "webhooks",
    "webhook_deliveries": "webhook_deliveries",
    "boundary_checks": "boundary_checks",
    "boundary_versions": "boundary_versions",
}


def _duplicate_key_error() -> type[Exception]:
    try:
        from pymongo.errors import DuplicateKeyError
    except ImportError:  # pragma: no cover - fake collections in tests
        return DuplicateId
    return DuplicateKeyError


class MongoCollection:
    def __init__(self, col: Any) -> None:
        self._col = col
        self._dup = _duplicate_key_error()

    def get(self, id_: str) -> Optional[dict]:
        return self._col.find_one({"_id": id_})

    def upsert(self, id_: str, doc: dict) -> None:
        try:
            self._col.replace_one({"_id": id_}, {**doc, "_id": id_}, upsert=True)
        except self._dup as exc:                  # a unique secondary index, e.g. external_ref
            raise DuplicateId(str(exc)) from exc

    def insert(self, id_: str, doc: dict) -> None:
        try:
            self._col.insert_one({**doc, "_id": id_})
        except self._dup as exc:
            raise DuplicateId(id_) from exc

    def set_fields(self, id_: str, fields: dict) -> bool:
        return self._col.update_one({"_id": id_}, {"$set": fields}).matched_count > 0

    def find(self, filter_: dict, sort: Sort = (), limit: int = 0, fields: Sequence[str] = ()) -> list[dict]:
        check_filter(filter_)
        cursor = self._col.find(filter_, {f: 1 for f in fields}) if fields else self._col.find(filter_)
        if sort:
            cursor = cursor.sort(list(sort))
        if limit:
            cursor = cursor.limit(limit)
        return [project(d, fields) for d in cursor] if fields else list(cursor)


def ensure_indexes(db: Any) -> None:
    """Idempotent. No 2dsphere index yet: farmer polygons that self-intersect would be
    rejected at write time; add it once WP5 validates and repairs geometry."""
    p = db[COLLECTIONS["parcels"]]
    p.create_index([("tenant", 1), ("external_ref", 1)], unique=True, name="tenant_external_ref",
                   partialFilterExpression={"external_ref": {"$type": "string"}})
    p.create_index([("lgd.state", 1), ("lgd.district", 1), ("lgd.village", 1)], name="lgd_place")
    db[COLLECTIONS["states"]].create_index([("parcel_id", 1), ("season", 1), ("year", 1), ("as_of", -1)],
                                           name="parcel_season_asof")
    o = db[COLLECTIONS["observations"]]
    o.create_index([("parcel_id", 1), ("kind", 1)], name="parcel_kind")
    o.create_index([("review_status", 1), ("reported_at", 1)], name="review_queue")
    a = db[COLLECTIONS["alerts"]]
    a.create_index([("parcel_id", 1), ("expires", 1)], name="parcel_expires")
    a.create_index([("delivered_at", 1), ("created_at", 1)], name="delivery_queue")
    db[COLLECTIONS["ground_truth"]].create_index([("season", 1), ("year", 1)], name="season_year")
    db[COLLECTIONS["rasters"]].create_index([("parcel_id", 1), ("product", 1), ("observed_on", 1)],
                                            name="parcel_product_date")
    db[COLLECTIONS["baselines"]].create_index([("village_key", 1), ("season", 1), ("year", 1), ("as_of", -1)],
                                              name="village_season_asof")
    db[COLLECTIONS["esg_projects"]].create_index([("tenant", 1), ("org_id", 1)], name="tenant_org")
    db[COLLECTIONS["esg_evidence"]].create_index([("project_id", 1), ("framework", 1), ("parcel_id", 1), ("check", 1)],
                                                 name="project_framework_parcel_check")
    db[COLLECTIONS["webhooks"]].create_index([("tenant", 1), ("active", 1)], name="tenant_active")
    db[COLLECTIONS["webhook_deliveries"]].create_index([("tenant", 1), ("status", 1), ("updated_at", -1)],
                                                       name="tenant_status_updated")
    db[COLLECTIONS["boundary_checks"]].create_index([("subject_id", 1), ("as_of", -1)], name="subject_asof")
    db[COLLECTIONS["boundary_checks"]].create_index([("tenant", 1), ("review_stage", 1), ("decision", 1)],
                                                    name="review_queue")
    db[COLLECTIONS["boundary_versions"]].create_index([("parcel_id", 1), ("version", 1)], name="parcel_version")


def connect(uri: str, database: str) -> Any:
    from pymongo import MongoClient

    return MongoClient(uri, serverSelectionTimeoutMS=8000)[database]
