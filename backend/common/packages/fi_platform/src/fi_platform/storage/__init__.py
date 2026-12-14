"""Storage interface (WP3): repositories over a swappable backend.

    from fi_platform.storage import storage_from_env
    store = storage_from_env()
    store.parcels.put(Parcel(geometry=..., lgd=Lgd(state="Gujarat", district="Rajkot")))

Feature code uses ``Storage`` only; it never imports a database driver.

Backends:
  * ``supabase`` (Postgres) -- Farm Monitoring records: parcels, state, observations,
    alerts, ground truth and the GeoTIFF index (``DATABASE_URL``). The GeoTIFF
    pixels go to the Supabase Storage bucket (``fi_platform.blobs``).
  * ``mongo`` -- MongoDB, the primary store of the credit and classification lines
    (``MONGODB_URI`` / ``MONGODB_DATABASE``).
  * ``memory`` -- tests and local runs.

``FI_STORAGE`` picks one explicitly; otherwise ``DATABASE_URL`` selects Supabase
and ``MONGODB_URI`` selects Mongo, in that order.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable

from .collection import Collection, DuplicateId, MemoryCollection
from .models import (Alert, EsgProject, EvidenceItem, GroundTruth, Lgd, Observation, Parcel, ParcelRaster,
                     ParcelSeasonState, VillageBaseline, WebhookDelivery, WebhookSubscription, BoundaryCheck,
                     BoundaryVersion, new_id,
                     normalize_geometry, stable_id, village_key)
from .repositories import (AlertRepository, BaselineRepository, Conflict, DeliveryRepository, EsgProjectRepository,
                           EvidenceRepository, GroundTruthRepository, ObservationRepository, ParcelRepository,
                           RasterRepository, StateRepository, WebhookRepository, BoundaryCheckRepository,
                           BoundaryVersionRepository)

STORAGE_ENV = "FI_STORAGE"          # "supabase" (alias "postgres"), "mongo" or "memory"
DATABASE_URL_ENV = "DATABASE_URL"


@dataclass(frozen=True)
class Storage:
    parcels: ParcelRepository
    states: StateRepository
    observations: ObservationRepository
    alerts: AlertRepository
    ground_truth: GroundTruthRepository
    rasters: RasterRepository
    baselines: BaselineRepository
    backend: str
    esg_projects: EsgProjectRepository = None  # type: ignore[assignment]  (set by Storage.over)
    esg_evidence: EvidenceRepository = None    # type: ignore[assignment]
    webhooks: WebhookRepository = None          # type: ignore[assignment]
    deliveries: DeliveryRepository = None       # type: ignore[assignment]
    boundary_checks: BoundaryCheckRepository = None      # type: ignore[assignment]
    boundary_versions: BoundaryVersionRepository = None  # type: ignore[assignment]

    @classmethod
    def over(cls, make: Callable[[str], Collection], backend: str) -> "Storage":
        return cls(parcels=ParcelRepository(make("parcels")), states=StateRepository(make("states")),
                   observations=ObservationRepository(make("observations")),
                   alerts=AlertRepository(make("alerts")),
                   ground_truth=GroundTruthRepository(make("ground_truth")),
                   rasters=RasterRepository(make("rasters")), baselines=BaselineRepository(make("baselines")),
                   backend=backend, esg_projects=EsgProjectRepository(make("esg_projects")),
                   esg_evidence=EvidenceRepository(make("esg_evidence")),
                   webhooks=WebhookRepository(make("webhooks")),
                   deliveries=DeliveryRepository(make("webhook_deliveries")),
                   boundary_checks=BoundaryCheckRepository(make("boundary_checks")),
                   boundary_versions=BoundaryVersionRepository(make("boundary_versions")))


def memory_storage() -> Storage:
    cols: dict[str, MemoryCollection] = {}
    return Storage.over(lambda name: cols.setdefault(name, MemoryCollection()), "memory")


def mongo_storage(db: Any, create_indexes: bool = True) -> Storage:
    from .mongo import COLLECTIONS, MongoCollection, ensure_indexes

    if create_indexes:
        ensure_indexes(db)
    return Storage.over(lambda name: MongoCollection(db[COLLECTIONS[name]]), "mongo")


def postgres_storage(conn: Any, create_schema: bool = True) -> Storage:
    """Supabase / Postgres. ``conn``: a DB-API connection in autocommit mode."""
    from .postgres import collection_factory, ensure_schema

    if create_schema:
        ensure_schema(conn)
    return Storage.over(collection_factory(conn), "supabase")


def resolve_backend() -> str:
    choice = (os.environ.get(STORAGE_ENV) or "").strip().lower()
    if choice in ("supabase", "postgres", "postgresql"):
        return "supabase"
    if choice in ("mongo", "memory"):
        return choice
    if choice:
        raise RuntimeError(f"{STORAGE_ENV}={choice!r}: use supabase, mongo or memory")
    if (os.environ.get(DATABASE_URL_ENV) or "").strip():
        return "supabase"
    if (os.environ.get("MONGODB_URI") or "").strip():
        return "mongo"
    raise RuntimeError("No storage configured: set DATABASE_URL (Supabase) or MONGODB_URI, "
                       f"or {STORAGE_ENV}=memory for a local run")


def storage_from_env() -> Storage:
    backend = resolve_backend()
    if backend == "memory":
        return memory_storage()
    if backend == "supabase":
        dsn = (os.environ.get(DATABASE_URL_ENV) or "").strip()
        if not dsn:
            raise RuntimeError(f"{STORAGE_ENV}=supabase needs {DATABASE_URL_ENV}")
        from .postgres import connect as pg_connect

        return postgres_storage(pg_connect(dsn))
    uri = (os.environ.get("MONGODB_URI") or "").strip()
    if not uri:
        raise RuntimeError("MONGODB_URI is not set")
    from .mongo import connect

    db_name = os.environ.get("MONGODB_DATABASE") or os.environ.get("MONGODB_DB") or "agristack"
    return mongo_storage(connect(uri, db_name))


__all__ = ["Alert", "Conflict", "DuplicateId", "EsgProject", "EvidenceItem", "GroundTruth", "Lgd", "Observation", "Parcel", "ParcelRaster",
           "ParcelSeasonState", "Storage", "VillageBaseline", "village_key", "memory_storage", "mongo_storage", "new_id", "normalize_geometry",
           "postgres_storage", "resolve_backend", "stable_id", "storage_from_env"]
