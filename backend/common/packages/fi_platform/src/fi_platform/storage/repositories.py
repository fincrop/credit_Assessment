"""Repositories: the only way feature code reads or writes parcel data (WP3).

Written once against ``Collection``; the backend (memory, Mongo, later PostGIS)
is chosen when the ``Storage`` is built. Callers never see a driver.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Generic, Optional, Type, TypeVar

from pydantic import BaseModel

from .collection import Collection, DuplicateId
from .models import (Alert, EsgProject, EvidenceItem, GroundTruth, Lgd, Observation, ObservationKind, Parcel,
                     ParcelRaster, ParcelSeasonState, ReviewStatus, VillageBaseline, WebhookDelivery,
                     WebhookSubscription, BoundaryCheck, BoundaryVersion, utcnow)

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
                   limit: int = 200, org_id: Optional[str] = None,
                   registered_by: Optional[str] = None) -> list[Parcel]:
        """A tenant's parcels for the operator console, newest first; optionally one
        organisation's, or one login's."""
        filter_: dict = {"tenant": tenant}
        if status:
            filter_["status"] = status
        if village:
            filter_["lgd.village"] = village
        if org_id:
            filter_["org_id"] = org_id
        if registered_by:
            filter_["registered_by"] = registered_by
        return self._many(filter_, sort=[("created_at", -1)], limit=limit)

    def assign_org(self, tenant: str, registered_by: str, org_id: Optional[str]) -> int:
        """Move every parcel a login registered into an organisation (None: out of any). Count moved."""
        moved = 0
        for p in self.for_tenant(tenant, registered_by=registered_by, limit=100000):
            if p.org_id != org_id and self._col.set_fields(p.parcel_id, {"org_id": org_id,
                                                                         "updated_at": utcnow().isoformat()}):
                moved += 1
        return moved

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

    def latest_for_parcels(self, parcel_ids: list[str], fields: tuple = ()) -> dict[str, dict]:
        """parcel_id -> its latest state as a plain dict with only ``fields`` (one query for a whole list)."""
        if not parcel_ids:
            return {}
        rows = self._col.find({"parcel_id": {"$in": list(parcel_ids)}}, [("as_of", -1), ("created_at", -1)], 0,
                              fields=tuple(dict.fromkeys(("parcel_id",) + tuple(fields))))
        out: dict[str, dict] = {}
        for r in rows:
            out.setdefault(r.get("parcel_id"), r)       # newest first: the first row per parcel wins
        return out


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

    def for_parcels(self, parcel_ids: list[str], fields: tuple = ()) -> dict[str, list[dict]]:
        """parcel_id -> its alerts as plain dicts with only ``fields`` (one query for a whole list)."""
        out: dict[str, list[dict]] = {pid: [] for pid in parcel_ids}
        if not parcel_ids:
            return out
        for r in self._col.find({"parcel_id": {"$in": list(parcel_ids)}}, [("starts", 1), ("type", 1)], 0,
                                fields=tuple(dict.fromkeys(("parcel_id",) + tuple(fields)))):
            out.setdefault(r.get("parcel_id"), []).append(r)
        return out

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

    # What a map date strip needs per image; the full record (keys, checksums, notes) stays behind.
    INDEX_FIELDS = ("raster_id", "product", "observed_on", "season", "year", "bounds", "stage", "sensor",
                    "clear_fraction", "meta.stats", "meta.preview_bounds", "meta.imputed", "meta.quality")

    def index_for_parcel(self, parcel_id: str, season: Optional[str] = None, year: Optional[int] = None) -> list[dict]:
        """A light listing of the parcel's images (plain dicts with INDEX_FIELDS), oldest first."""
        filter_: dict = {"parcel_id": parcel_id}
        if season:
            filter_["season"] = season
        if year is not None:
            filter_["year"] = year
        return self._col.find(filter_, [("observed_on", 1), ("product", 1)], 0, fields=self.INDEX_FIELDS)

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


class EsgProjectRepository(_Repo[EsgProject]):
    """ESG & Carbon projects. Visibility follows the same organisation rule as parcels."""
    model, id_field = EsgProject, "project_id"

    def put(self, project: EsgProject) -> EsgProject:
        old = self.get(project.project_id)
        project = project.model_copy(update={
            "created_at": old.created_at if old else project.created_at, "updated_at": utcnow()})
        self._col.upsert(project.project_id, self._doc(project))
        return project

    def for_tenant(self, tenant: str, org_id: Optional[str] = None, created_by: Optional[str] = None,
                   limit: int = 500) -> list[EsgProject]:
        filter_: dict = {"tenant": tenant}
        if org_id:
            filter_["org_id"] = org_id
        if created_by:
            filter_["created_by"] = created_by
        return self._many(filter_, sort=[("created_at", -1)], limit=limit)


class EvidenceRepository(_Repo[EvidenceItem]):
    """Evidence items of ESG projects. A re-run of a check supersedes the previous item
    for the same project, parcel, framework and check; history is kept, never deleted."""
    model, id_field = EvidenceItem, "evidence_id"

    def put(self, item: EvidenceItem) -> EvidenceItem:
        old = self.get(item.evidence_id)
        item = item.model_copy(update={
            "created_at": old.created_at if old else item.created_at, "updated_at": utcnow()})
        self._col.upsert(item.evidence_id, self._doc(item))
        return item

    def add_check(self, item: EvidenceItem) -> EvidenceItem:
        """Store a fresh check result and mark earlier results of the same check superseded."""
        if item.check:
            for prev in self.for_project(item.project_id, framework=item.framework, parcel_id=item.parcel_id,
                                         check=item.check):
                if prev.evidence_id != item.evidence_id:
                    self._col.set_fields(prev.evidence_id, {"superseded": True, "updated_at": utcnow().isoformat()})
        return self.put(item)

    def for_project(self, project_id: str, framework: Optional[str] = None, parcel_id: Optional[str] = None,
                    check: Optional[str] = None, include_superseded: bool = False,
                    limit: int = 5000) -> list[EvidenceItem]:
        filter_: dict = {"project_id": project_id}
        if framework:
            filter_["framework"] = framework
        if parcel_id:
            filter_["parcel_id"] = parcel_id
        if check:
            filter_["check"] = check
        if not include_superseded:
            filter_["superseded"] = False
        return self._many(filter_, sort=[("created_at", -1)], limit=limit)

    def review(self, evidence_id: str, status: str, reviewer: str, note: Optional[str] = None) -> bool:
        return self._col.set_fields(evidence_id, {
            "status": status, "reviewed_by": reviewer, "reviewed_at": utcnow().isoformat(),
            "review_note": note, "updated_at": utcnow().isoformat()})



class WebhookRepository(_Repo[WebhookSubscription]):
    """Webhook subscriptions per tenant (WP8)."""
    model, id_field = WebhookSubscription, "webhook_id"

    def put(self, hook: WebhookSubscription) -> WebhookSubscription:
        hook = hook.model_copy(update={"updated_at": utcnow()})
        self._col.upsert(hook.webhook_id, self._doc(hook))
        return hook

    def for_tenant(self, tenant: str, active_only: bool = True) -> list[WebhookSubscription]:
        filter_: dict = {"tenant": tenant}
        if active_only:
            filter_["active"] = True
        return self._many(filter_, sort=[("created_at", 1)])

    def deactivate(self, webhook_id: str) -> bool:
        return self._col.set_fields(webhook_id, {"active": False, "updated_at": utcnow().isoformat()})


class DeliveryRepository(_Repo[WebhookDelivery]):
    """Webhook delivery log (WP8): one record per subscription and event."""
    model, id_field = WebhookDelivery, "delivery_id"

    def put(self, delivery: WebhookDelivery) -> WebhookDelivery:
        delivery = delivery.model_copy(update={"updated_at": utcnow()})
        self._col.upsert(delivery.delivery_id, self._doc(delivery))
        return delivery

    def for_tenant(self, tenant: str, limit: int = 200, status: Optional[str] = None) -> list[WebhookDelivery]:
        filter_: dict = {"tenant": tenant}
        if status:
            filter_["status"] = status
        return self._many(filter_, sort=[("updated_at", -1)], limit=limit)



class BoundaryCheckRepository(_Repo[BoundaryCheck]):
    """S18 boundary checks: per parcel per run; the review queue is the ``suggested`` ones without a decision."""
    model, id_field = BoundaryCheck, "check_id"

    def put(self, check: BoundaryCheck) -> BoundaryCheck:
        self._col.upsert(check.check_id, self._doc(check))
        return check

    def for_subject(self, subject_id: str, limit: int = 0) -> list[BoundaryCheck]:
        return self._many({"subject_id": subject_id}, sort=[("as_of", -1), ("created_at", -1)], limit=limit)

    def latest(self, subject_id: str) -> Optional[BoundaryCheck]:
        found = self.for_subject(subject_id, limit=1)
        return found[0] if found else None

    def review_queue(self, tenant: str, limit: int = 200) -> list[BoundaryCheck]:
        return self._many({"tenant": tenant, "review_stage": "suggested", "decision": None},
                          sort=[("as_of", -1)], limit=limit)

    def decide(self, check_id: str, decision: str, by: Optional[str], note: Optional[str] = None) -> bool:
        return self._col.set_fields(check_id, {"decision": decision, "decided_by": by,
                                               "decided_at": utcnow().isoformat(), "decision_note": note})


class BoundaryVersionRepository(_Repo[BoundaryVersion]):
    """A parcel's boundary history (S18)."""
    model, id_field = BoundaryVersion, "version_id"

    def add(self, version: BoundaryVersion) -> BoundaryVersion:
        self._col.upsert(version.version_id, self._doc(version))
        return version

    def for_parcel(self, parcel_id: str) -> list[BoundaryVersion]:
        return self._many({"parcel_id": parcel_id}, sort=[("version", 1)])
