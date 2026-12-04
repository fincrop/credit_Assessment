"""ESG & Carbon API (/v1/esg), behind the service key like every component.

  GET    /v1/esg/frameworks                          checklists the platform can run
  GET    /v1/esg/projects                            projects this login may see
  POST   /v1/esg/projects                            create (name, frameworks, parcel_ids, commodity, period)
  GET    /v1/esg/projects/{id}                       project + plots + per-framework requirement matrix
  PATCH  /v1/esg/projects/{id}                       rename, add or remove plots or frameworks, archive
  POST   /v1/esg/projects/{id}/checks                run a framework's automatic checks (background)
  GET    /v1/esg/runs/{run_id}                       progress of a check run
  GET    /v1/esg/projects/{id}/evidence              evidence items (?framework=&parcel_id=)
  POST   /v1/esg/projects/{id}/evidence              record a document, field visit or other evidence
  PATCH  /v1/esg/evidence/{evidence_id}              review: set its status with a note
  PATCH  /v1/esg/projects/{id}/requirements/{req}    the team's own status and note for a requirement
  GET    /v1/esg/projects/{id}/pack                  evidence pack (?framework=&format=json|csv|geojson)
  POST   /v1/esg/calc/vm0051                         VM0051 QA3 methane estimate (indicative)
  POST   /v1/esg/calc/vm0047-benchmark               VM0047 performance benchmark maths

Visibility follows the organisation rule (request_scope): a head sees the organisation's
projects, a field executive their own, Super Admin all. A project may only include plots
the caller can see.
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field

from request_scope import current, read_scope, shared_storage, tenant as _tenant

from esg_carbon import frameworks as fw
from esg_carbon import service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/esg", tags=["esg & carbon"], dependencies=[Depends(read_scope)])

EVIDENCE_STATUSES = ("not_assessed", "missing", "available_unreviewed", "quality_checked", "sufficient_internal",
                     "insufficient", "requires_field", "requires_specialist", "accepted_by_team", "submitted",
                     "external_accepted", "external_rejected")
REQUIREMENT_STATUSES = ("open", "in_progress", "accepted_by_team", "not_applicable")


def get_storage():
    return shared_storage()


def get_forest_stats():
    """Earth Engine forest statistics; tests override this dependency."""
    return None


def get_providers():
    """Data sources for the satellite checks (Earth Engine by default); tests override this."""
    return service.Providers()


# ------------------------------------------------------------------ helpers
def _project(store, project_id: str, tenant: str):
    p = store.esg_projects.get(project_id)
    if p is None or p.tenant != tenant or not current().sees(p.org_id, p.created_by):
        raise HTTPException(status_code=404, detail="project not found")
    return p


def _parcels(store, ids: List[str], tenant: str, strict: bool = True):
    out = []
    for pid in dict.fromkeys(ids):
        p = store.parcels.get(pid)
        ok = p is not None and p.tenant == tenant and current().sees(p.org_id, p.registered_by)
        if ok:
            out.append(p)
        elif strict:
            raise HTTPException(status_code=422, detail=f"plot {pid} not found")
    return out


def _check_frameworks(names: List[str]) -> List[str]:
    known = {f["framework"] for f in fw.available()}
    bad = [n for n in names if n not in known]
    if bad:
        raise HTTPException(status_code=422, detail=f"unknown framework(s): {', '.join(bad)}")
    return list(dict.fromkeys(names))


def _boundary_fields(geometry: Optional[Dict[str, Any]], source: Optional[str]) -> Dict[str, Any]:
    """Validated boundary fields for a project, or a 422 explaining what is wrong."""
    if geometry is None:
        return {}
    try:
        clean, ha = service.clean_boundary(geometry)
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=f"project boundary: {exc}") from exc
    return {"boundary": clean, "boundary_area_ha": ha, "boundary_source": source or "drawn"}


def _summary(store, project) -> Dict[str, Any]:
    out = project.model_dump(mode="json", exclude={"requirement_status"})
    ev = store.esg_evidence.for_project(project.project_id)
    risks: Dict[str, int] = {}
    worst_by_parcel: Dict[str, str] = {}
    for e in ev:
        if e.check and e.parcel_id:
            r = (e.result or {}).get("risk", "unknown")
            cur = worst_by_parcel.get(e.parcel_id)
            if cur is None or service.RISK_ORDER.get(r, 1) < service.RISK_ORDER.get(cur, 1):
                worst_by_parcel[e.parcel_id] = r
    for r in worst_by_parcel.values():
        risks[r] = risks.get(r, 0) + 1
    out["plots"] = len(project.parcel_ids)
    out["plots_by_risk"] = risks
    out["evidence_items"] = len(ev)
    out["last_evidence_at"] = max((e.created_at for e in ev), default=None)
    return out


# ------------------------------------------------------------------ frameworks
@router.get("/frameworks")
def list_frameworks() -> Dict[str, Any]:
    return {"frameworks": fw.available()}


@router.get("/frameworks/{framework}")
def get_framework(framework: str) -> Dict[str, Any]:
    try:
        doc = fw.load(framework)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="unknown framework") from exc
    return doc


# ------------------------------------------------------------------ projects
class ProjectIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    frameworks: List[str] = Field(min_length=1)
    parcel_ids: List[str] = Field(default_factory=list, max_length=5000)
    # The project area: GeoJSON Polygon / MultiPolygon drawn or uploaded in the console.
    boundary: Optional[Dict[str, Any]] = None
    boundary_source: Optional[str] = Field(default=None, pattern="^(drawn|uploaded|farms)$")
    commodity: Optional[str] = Field(default=None, max_length=80)
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=4000)


class ProjectPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=200)
    frameworks: Optional[List[str]] = None
    parcel_ids: Optional[List[str]] = Field(default=None, max_length=5000)
    boundary: Optional[Dict[str, Any]] = None
    boundary_source: Optional[str] = Field(default=None, pattern="^(drawn|uploaded|farms)$")
    commodity: Optional[str] = Field(default=None, max_length=80)
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=4000)
    status: Optional[str] = Field(default=None, pattern="^(active|archived)$")


@router.get("/projects")
def list_projects(x_tenant: Optional[str] = Header(default=None), store=Depends(get_storage)) -> Dict[str, Any]:
    s = current()
    projects = store.esg_projects.for_tenant(_tenant(x_tenant), org_id=s.org, created_by=s.user)
    return {"projects": [_summary(store, p) for p in projects]}


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, x_tenant: Optional[str] = Header(default=None),
                   store=Depends(get_storage)) -> Dict[str, Any]:
    from fi_platform.storage import EsgProject

    tenant = _tenant(x_tenant)
    if body.period_start and body.period_end and body.period_end < body.period_start:
        raise HTTPException(status_code=422, detail="the period ends before it starts")
    parcels = _parcels(store, body.parcel_ids, tenant)
    s = current()
    project = store.esg_projects.put(EsgProject(
        tenant=tenant, org_id=s.actor_org, created_by=s.actor, name=body.name.strip(),
        frameworks=_check_frameworks(body.frameworks), parcel_ids=[p.parcel_id for p in parcels],
        commodity=body.commodity, period_start=body.period_start, period_end=body.period_end, notes=body.notes,
        **_boundary_fields(body.boundary, body.boundary_source)))
    return _summary(store, project)


@router.get("/projects/{project_id}")
def get_project(project_id: str, x_tenant: Optional[str] = Header(default=None),
                store=Depends(get_storage)) -> Dict[str, Any]:
    tenant = _tenant(x_tenant)
    project = _project(store, project_id, tenant)
    parcels = _parcels(store, project.parcel_ids, tenant, strict=False)
    out = _summary(store, project)
    out["requirement_status"] = project.requirement_status
    out["by_framework"] = {f: {"requirements": service.requirement_matrix(store, project, f),
                               "plots": service.parcel_rows(store, project, f, parcels)}
                           for f in project.frameworks}
    out["hidden_plots"] = len(project.parcel_ids) - len(parcels)
    out["plots_outside_boundary"] = service.farms_outside(project.boundary, parcels)
    return out


@router.patch("/projects/{project_id}")
def patch_project(project_id: str, body: ProjectPatch, x_tenant: Optional[str] = Header(default=None),
                  store=Depends(get_storage)) -> Dict[str, Any]:
    tenant = _tenant(x_tenant)
    project = _project(store, project_id, tenant)
    change: Dict[str, Any] = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if "frameworks" in change:
        change["frameworks"] = _check_frameworks(change["frameworks"])
    if "parcel_ids" in change:
        change["parcel_ids"] = [p.parcel_id for p in _parcels(store, change["parcel_ids"], tenant)]
    if "name" in change:
        change["name"] = change["name"].strip()
    if "boundary" in change:
        change.update(_boundary_fields(change.pop("boundary"), change.pop("boundary_source", None)))
    project = store.esg_projects.put(project.model_copy(update=change))
    return _summary(store, project)


@router.post("/projects/{project_id}/boundary/from-farms")
def boundary_from_farms(project_id: str, x_tenant: Optional[str] = Header(default=None),
                        store=Depends(get_storage)) -> Dict[str, Any]:
    """Set the project boundary to the union of its farms' outlines."""
    tenant = _tenant(x_tenant)
    project = _project(store, project_id, tenant)
    outline = service.farms_outline(_parcels(store, project.parcel_ids, tenant, strict=False))
    if outline is None:
        raise HTTPException(status_code=422, detail="the project has no farms with a drawn boundary")
    project = store.esg_projects.put(project.model_copy(update=_boundary_fields(outline, "farms")))
    return _summary(store, project)


@router.delete("/projects/{project_id}/boundary")
def clear_boundary(project_id: str, x_tenant: Optional[str] = Header(default=None),
                   store=Depends(get_storage)) -> Dict[str, Any]:
    tenant = _tenant(x_tenant)
    project = _project(store, project_id, tenant)
    project = store.esg_projects.put(project.model_copy(
        update={"boundary": None, "boundary_source": None, "boundary_area_ha": None}))
    return _summary(store, project)


@router.get("/projects/{project_id}/boundary.geojson")
def boundary_download(project_id: str, x_tenant: Optional[str] = Header(default=None),
                      store=Depends(get_storage)) -> Dict[str, Any]:
    """The project outline and its farms as GeoJSON (WGS84)."""
    tenant = _tenant(x_tenant)
    project = _project(store, project_id, tenant)
    return service.boundary_geojson(project, _parcels(store, project.parcel_ids, tenant, strict=False))


# ------------------------------------------------------------------ check runs
class CheckRunIn(BaseModel):
    framework: str
    parcel_ids: Optional[List[str]] = None            # default: every plot of the project


_RUNS: Dict[str, Dict[str, Any]] = {}
_RUNS_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _execute(run_id: str, store, project, framework: str, parcels, actor, forest_stats, providers=None) -> None:
    def progress(msg: str) -> None:
        with _RUNS_LOCK:
            _RUNS[run_id]["message"] = msg

    with _RUNS_LOCK:
        _RUNS[run_id]["status"] = "running"
    try:
        items = service.run_checks(store, project, framework, parcels, actor=actor, forest_stats=forest_stats,
                                   providers=providers, progress=progress)
        with _RUNS_LOCK:
            _RUNS[run_id].update(status="done", message="Finished", evidence=len(items), finished_at=_now())
    except Exception as exc:  # noqa: BLE001 - the console must learn that the run died
        logger.exception("esg check run %s failed", run_id)
        with _RUNS_LOCK:
            _RUNS[run_id].update(status="failed", message=str(exc)[:400], finished_at=_now())


@router.post("/projects/{project_id}/checks", status_code=202)
def start_checks(project_id: str, body: CheckRunIn, background_tasks: BackgroundTasks,
                 x_tenant: Optional[str] = Header(default=None), store=Depends(get_storage),
                 forest_stats=Depends(get_forest_stats), providers=Depends(get_providers)) -> Dict[str, Any]:
    tenant = _tenant(x_tenant)
    project = _project(store, project_id, tenant)
    if body.framework not in project.frameworks:
        raise HTTPException(status_code=422, detail=f"the project does not use {body.framework}")
    ids = body.parcel_ids or project.parcel_ids
    ids = [i for i in ids if i in set(project.parcel_ids)]
    parcels = _parcels(store, ids, tenant, strict=False)
    if not parcels:
        raise HTTPException(status_code=422, detail="the project has no plots to check")
    run_id = f"esgrun_{uuid.uuid4().hex[:10]}"
    with _RUNS_LOCK:
        _RUNS[run_id] = {"run_id": run_id, "tenant": tenant, "project_id": project_id, "framework": body.framework,
                         "status": "queued", "message": "Queued", "plots": len(parcels), "started_at": _now(),
                         "finished_at": None}
    background_tasks.add_task(_execute, run_id, store, project, body.framework, parcels, current().actor,
                              forest_stats, providers)
    return {"run_id": run_id, "plots": len(parcels)}


@router.get("/runs/{run_id}")
def run_status(run_id: str, x_tenant: Optional[str] = Header(default=None),
               store=Depends(get_storage)) -> Dict[str, Any]:
    with _RUNS_LOCK:
        run = dict(_RUNS.get(run_id) or {})
    if not run or run.get("tenant") != _tenant(x_tenant):
        raise HTTPException(status_code=404, detail="run not found (it ended before a restart, or never started)")
    _project(store, run["project_id"], run["tenant"])           # same visibility as the project
    return {k: v for k, v in run.items() if k != "tenant"}


# ------------------------------------------------------------------ evidence
class EvidenceIn(BaseModel):
    framework: str
    requirement_ids: List[str] = Field(min_length=1)
    parcel_id: Optional[str] = None
    kind: str = Field(default="document", pattern="^(document|field|record|calculation)$")
    title: str = Field(min_length=2, max_length=300)
    note: Optional[str] = Field(default=None, max_length=4000)
    reference: Optional[str] = Field(default=None, max_length=1000)   # file link, document number, visit id


class ReviewIn(BaseModel):
    status: str
    note: Optional[str] = Field(default=None, max_length=2000)


class RequirementIn(BaseModel):
    status: str
    note: Optional[str] = Field(default=None, max_length=2000)


@router.get("/projects/{project_id}/evidence")
def list_evidence(project_id: str, framework: Optional[str] = None, parcel_id: Optional[str] = None,
                  include_superseded: bool = False, x_tenant: Optional[str] = Header(default=None),
                  store=Depends(get_storage)) -> Dict[str, Any]:
    project = _project(store, project_id, _tenant(x_tenant))
    items = store.esg_evidence.for_project(project.project_id, framework=framework, parcel_id=parcel_id,
                                           include_superseded=include_superseded)
    return {"evidence": [e.model_dump(mode="json") for e in items]}


@router.post("/projects/{project_id}/evidence", status_code=201)
def add_evidence(project_id: str, body: EvidenceIn, x_tenant: Optional[str] = Header(default=None),
                 store=Depends(get_storage)) -> Dict[str, Any]:
    from fi_platform.storage import EvidenceItem

    tenant = _tenant(x_tenant)
    project = _project(store, project_id, tenant)
    if body.framework not in project.frameworks:
        raise HTTPException(status_code=422, detail=f"the project does not use {body.framework}")
    unknown = [r for r in body.requirement_ids if fw.requirement(body.framework, r) is None]
    if unknown:
        raise HTTPException(status_code=422, detail=f"unknown requirement(s): {', '.join(unknown)}")
    if body.parcel_id and body.parcel_id not in project.parcel_ids:
        raise HTTPException(status_code=422, detail="that plot is not in the project")
    item = store.esg_evidence.put(EvidenceItem(
        project_id=project.project_id, parcel_id=body.parcel_id, framework=body.framework,
        requirement_ids=body.requirement_ids, kind=body.kind, title=body.title.strip(),
        result={"note": body.note, "reference": body.reference},
        provenance={"source": "recorded by the project team", "recorded_by": current().actor},
        status="available_unreviewed", created_by=current().actor))
    return item.model_dump(mode="json")


@router.patch("/evidence/{evidence_id}")
def review_evidence(evidence_id: str, body: ReviewIn, x_tenant: Optional[str] = Header(default=None),
                    store=Depends(get_storage)) -> Dict[str, Any]:
    if body.status not in EVIDENCE_STATUSES:
        raise HTTPException(status_code=422, detail="unknown status")
    item = store.esg_evidence.get(evidence_id)
    if item is None:
        raise HTTPException(status_code=404, detail="evidence not found")
    _project(store, item.project_id, _tenant(x_tenant))
    store.esg_evidence.review(evidence_id, body.status, current().actor or "unknown", body.note)
    return store.esg_evidence.get(evidence_id).model_dump(mode="json")


@router.patch("/projects/{project_id}/requirements/{req_id}")
def set_requirement(project_id: str, req_id: str, body: RequirementIn, x_tenant: Optional[str] = Header(default=None),
                    store=Depends(get_storage)) -> Dict[str, Any]:
    project = _project(store, project_id, _tenant(x_tenant))
    if body.status not in REQUIREMENT_STATUSES:
        raise HTTPException(status_code=422, detail="unknown status")
    if not any(fw.requirement(f, req_id) for f in project.frameworks):
        raise HTTPException(status_code=404, detail="requirement not in this project's frameworks")
    status = dict(project.requirement_status or {})
    status[req_id] = {"status": body.status, "note": body.note, "by": current().actor, "at": _now()}
    project = store.esg_projects.put(project.model_copy(update={"requirement_status": status}))
    return {"requirement_status": project.requirement_status}


# ------------------------------------------------------------------ pack
@router.get("/projects/{project_id}/pack")
def evidence_pack(project_id: str, framework: str = Query(...), format: str = Query("json", pattern="^(json|csv|geojson)$"),
                  x_tenant: Optional[str] = Header(default=None), store=Depends(get_storage)):
    tenant = _tenant(x_tenant)
    project = _project(store, project_id, tenant)
    if framework not in project.frameworks:
        raise HTTPException(status_code=422, detail=f"the project does not use {framework}")
    parcels = _parcels(store, project.parcel_ids, tenant, strict=False)
    if format == "geojson":
        name = f"{project.name[:40].replace(' ', '_')}_plots.geojson"
        return Response(content=json.dumps(service.geolocation_geojson(project, parcels)), media_type="application/geo+json",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    if format == "csv":
        body = service.register_csv(store, project, framework, parcels)
        name = f"{project.name[:40].replace(' ', '_')}_{framework}_evidence_register.csv"
        return Response(content=body, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    return service.pack(store, project, framework, parcels)


# ------------------------------------------------------------------ calculators (indicative, never credits)
class Vm0051Scenario(BaseModel):
    water_regime: str
    preseason: str
    cultivation_days: float = Field(ge=30, le=250)
    amendments: List[Dict[str, Any]] = Field(default_factory=list)


class Vm0051Unit(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    area_ha: float = Field(gt=0, le=1_000_000)
    baseline: Vm0051Scenario
    project: Vm0051Scenario


class Vm0051CalcIn(BaseModel):
    units: List[Vm0051Unit] = Field(min_length=1, max_length=500)
    efc: float
    efc_source: str = Field(min_length=2, max_length=300)
    gwp_ch4: float


@router.post("/calc/vm0051")
def calc_vm0051(body: Vm0051CalcIn) -> Dict[str, Any]:
    """VM0051 v1.1 QA3 soil-methane estimate with the full equation trace."""
    from esg_carbon import calc

    try:
        return calc.vm0051_qa3([u.model_dump() for u in body.units], body.efc, body.efc_source, body.gwp_ch4)
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class SeriesIn(BaseModel):
    t: List[float] = Field(min_length=3, max_length=100_000)
    y: List[float] = Field(min_length=3, max_length=100_000)
    w: Optional[List[float]] = None


class PbIn(BaseModel):
    control: SeriesIn
    project: SeriesIn


@router.post("/calc/vm0047-benchmark")
def calc_vm0047_benchmark(body: PbIn) -> Dict[str, Any]:
    """VM0047 Appendix 1: weighted slopes of the stocking index, Z test and performance benchmark."""
    from esg_carbon import calc

    try:
        c = calc.wls_slope(body.control.t, body.control.y, body.control.w)
        p = calc.wls_slope(body.project.t, body.project.y, body.project.w)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"control": c, "project": p, **calc.performance_benchmark(c, p), "disclaimer": calc.DISCLAIMER}
