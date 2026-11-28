"""Repositories: the only way feature code reads or writes parcel data (WP3).

Written once against ``Collection``; the backend (memory, Mongo, later PostGIS)
is chosen when the ``Storage`` is built. Callers never see a driver.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Generic, Optional, Type, TypeVar

from pydantic import BaseModel

from .collection import Collection, DuplicateId
from .models import (Alert, GroundTruth, Lgd, Observation, ObservationKind, Parcel, ParcelRaster,
                     ParcelSeasonState, ReviewStatus, VillageBaseline, utcnow)

M = TypeVar("M", bound=BaseModel)


class Conflict(Exception):
    """A write would break a uniqueness rule (e.g. the same external_ref on two parcels)."""


class _Repo(Generic[M]):
    model: Type[M]
    id_field: str

    def __init__(self, col: Collection) -> None:
        self._col = col

    def _doc(self, obj: M) -> dict:
        return obj.model_dump(mode="json")

    def _obj(self, doc: Optional[dict]) -> Optional[M]:
        if doc is None:
            return None
        doc = {k: v for k, v in doc.items() if k != "_id"}
        return self.model.model_validate(doc)

    def _many(self, filter_: dict, sort=(), limit: int = 0) -> list[M]:
        return [self._obj(d) for d in self._col.find(filter_, sort, limit)]

    def get(self, id_: str) -> Optional[M]:
        return self._obj(self._col.get(id_))


class ParcelRepository(_Repo[Parcel]):
    model, id_field = Parcel, "parcel_id"

    def put(self, parcel: Parcel) -> Parcel:
        """Create or replace. Keeps ``created_at``; one external_ref per tenant."""
        if parcel.external_ref:
            other = self.by_external_ref(parcel.tenant, parcel.external_ref)
            if other and other.parcel_id != parcel.parcel_id:
                raise Conflict(f"external_ref {parcel.external_ref!r} already belongs to {other.parcel_id}")
        old = self.get(parcel.parcel_id)
        parcel = parcel.model_copy(update={
            "created_at": old.created_at if old else parcel.created_at, "updated_at": utcnow()})
        try:
            self._col.upsert(parcel.parcel_id, self._doc(parcel))
        except DuplicateId as exc:                       # backend unique index caught a race
            raise Conflict(str(exc)) from exc
        return parcel

    def by_external_ref(self, tenant: str, external_ref: str) -> Optional[Parcel]:
        found = self._many({"tenant": tenant, "external_ref": external_ref}, limit=1)
        return found[0] if found else None

    def in_place(self, lgd: Lgd | dict, tenant: Optional[str] = None, active_only: bool = True) -> list[Parcel]:
        """Parcels in a village / taluka / district: every given LGD field must match."""
        lgd = lgd.model_dump() if isinstance(lgd, Lgd) else dict(lgd)
        filter_ = {f"lgd.{k}": v for k, v in lgd.items() if v not in (None, "")}
        if not filter_:
            raise ValueError("give at least one LGD field")
        if tenant:
            filter_["tenant"] = tenant
        if active_only:
            filter_["status"] = "active"
        return self._many(filter_, sort=[("parcel_id", 1)])

    def for_tenant(self, tenant: str, status: Optional[str] = None, village: Optional[str] = None,
                   limit: int = 200) -> list[Parcel]:
        """A tenant's parcels for the operator console, newest first."""
        filter_: dict = {"tenant": tenant}
        if status:
            filter_["status"] = status
        if village:
            filter_["lgd.village"] = village
        return self._many(filter_, sort=[("created_at", -1)], limit=limit)

    def retire(self, parcel_id: str) -> bool:
        return self._col.set_fields(parcel_id, {"status": "retired", "updated_at": utcnow().isoformat()})


class StateRepository(_Repo[ParcelSeasonState]):
    model, id_field = ParcelSeasonState, "state_id"

    def put(self, state: ParcelSeasonState) -> ParcelSeasonState:
        """One record per parcel, season and as-of date; a rerun for the same date replaces it."""
        self._col.upsert(state.state_id, self._doc(state))
        return state

    def history(self, parcel_id: str, season: Optional[str] = None, year: Optional[int] = None) -> list[ParcelSeasonState]:
        filter_: dict = {"parcel_id": parcel_id}
        if season:
            filter_["season"] = season
        if year is not None:
            filter_["year"] = year
        return self._many(filter_, sort=[("as_of", 1), ("created_at", 1)])

    def latest(self, parcel_id: str, season: Optional[str] = None, year: Optional[int] = None) -> Optional[ParcelSeasonState]:
        filter_: dict = {"parcel_id": parcel_id}
        if season:
            filter_["season"] = season
        if year is not None:
            filter_["year"] = year
        found = self._many(filter_, sort=[("as_of", -1), ("created_at", -1)], limit=1)
        return found[0] if found else None


class ObservationRepository(_Repo[Observation]):
    model, id_field = Observation, "observation_id"

    def add(self, obs: Observation) -> Observation:
        try:
            self._col.insert(obs.observation_id, self._doc(obs))
        except DuplicateId as exc:
            raise Conflict(f"observation {obs.observation_id} already exists") from exc
        return obs

    def for_parcel(self, parcel_id: str, kind: Optional[ObservationKind] = None) -> list[Observation]:
        filter_: dict = {"parcel_id": parcel_id}
        if kind:
            filter_["kind"] = kind
        return self._many(filter_, sort=[("observed_on", 1), ("reported_at", 1)])

    def pending(self, limit: int = 100) -> list[Observation]:
        return self._many({"review_status": "pending"}, sort=[("reported_at", 1)], limit=limit)

    def review(self, observation_id: str, status: ReviewStatus, reviewer: str) -> bool:
        if status == "pending":
            raise ValueError("a review sets accepted or rejected")
        return self._col.set_fields(observation_id, {"review_status": status, "reviewed_by": reviewer})


class AlertRepository(_Repo[Alert]):
    model, id_field = Alert, "alert_id"

    def add(self, alert: Alert) -> bool:
        """Idempotent on ``alert_id`` (= webhook event_id). Returns False if it already existed."""
        try:
            self._col.insert(alert.alert_id, self._doc(alert))
        except DuplicateId:
            return False
        return True

    def replace(self, alert: Alert) -> Alert:
        """Rewrite an existing alert in place (same alert_id), e.g. a window re-estimated by a later run."""
        self._col.upsert(alert.alert_id, self._doc(alert))
        return alert

    def for_parcel(self, parcel_id: str, active_on: Optional[date] = None) -> list[Alert]:
        filter_: dict = {"parcel_id": parcel_id}
        if active_on is not None:
            filter_["starts"] = {"$lte": active_on.isoformat()}
            filter_["expires"] = {"$gte": active_on.isoformat()}
        return self._many(filter_, sort=[("starts", 1), ("type", 1)])

    def undelivered(self, limit: int = 100) -> list[Alert]:
        return self._many({"delivered_at": None}, sort=[("created_at", 1)], limit=limit)

    def mark_delivered(self, alert_id: str, at: Optional[datetime] = None) -> bool:
        return self._col.set_fields(alert_id, {"delivered_at": (at or utcnow()).isoformat()})


class GroundTruthRepository(_Repo[GroundTruth]):
    model, id_field = GroundTruth, "gt_id"

    def put(self, gt: GroundTruth) -> GroundTruth:
        """One label per parcel-season; a later review replaces it."""
        self._col.upsert(gt.gt_id, self._doc(gt))
        return gt

    def for_parcel(self, parcel_id: str) -> list[GroundTruth]:
        return self._many({"parcel_id": parcel_id}, sort=[("year", 1), ("season", 1)])

    def for_season(self, season: str, year: int) -> list[GroundTruth]:
        return self._many({"season": season, "year": year}, sort=[("parcel_id", 1)])


class RasterRepository(_Repo[ParcelRaster]):
    """Index of archived per-parcel GeoTIFFs (pixels are in the blob store)."""
    model, id_field = ParcelRaster, "raster_id"

    def put(self, raster: ParcelRaster) -> ParcelRaster:
        """Idempotent on (parcel, product, date, season): re-archiving a run replaces the record."""
        self._col.upsert(raster.raster_id, self._doc(raster))
        return raster

    def for_parcel(self, parcel_id: str, product: Optional[str] = None, since: Optional[date] = None,
                   limit: int = 0) -> list[ParcelRaster]:
        filter_: dict = {"parcel_id": parcel_id}
        if product:
            filter_["product"] = product
        if since is not None:
            filter_["observed_on"] = {"$gte": since.isoformat()}
        return self._many(filter_, sort=[("observed_on", 1), ("product", 1)], limit=limit)

    def latest(self, parcel_id: str, product: str) -> Optional[ParcelRaster]:
        found = self._many({"parcel_id": parcel_id, "product": product}, sort=[("observed_on", -1)], limit=1)
        return found[0] if found else None


class BaselineRepository(_Repo[VillageBaseline]):
    """Village season baselines (WP6), one per village, season and as-of date."""
    model, id_field = VillageBaseline, "baseline_id"

    def put(self, baseline: VillageBaseline) -> VillageBaseline:
        self._col.upsert(baseline.baseline_id, self._doc(baseline))
        return baseline

    def latest(self, village_key: str, season: Optional[str] = None, year: Optional[int] = None,
               on_or_before: Optional[date] = None) -> Optional[VillageBaseline]:
        filter_: dict = {"village_key": village_key}
        if season:
            filter_["season"] = season
        if year is not None:
            filter_["year"] = year
        if on_or_before is not None:
            filter_["as_of"] = {"$lte": on_or_before.isoformat()}
        found = self._many(filter_, sort=[("as_of", -1), ("created_at", -1)], limit=1)
        return found[0] if found else None

    def history(self, village_key: str, season: Optional[str] = None, year: Optional[int] = None) -> list[VillageBaseline]:
        filter_: dict = {"village_key": village_key}
        if season:
            filter_["season"] = season
        if year is not None:
            filter_["year"] = year
        return self._many(filter_, sort=[("as_of", 1)])
