"""ESG project logic: run a framework's checks, build its requirement matrix, assemble a pack.

Shared by every framework. A framework is its checklist (``frameworks``) plus the checks it
names (``checks``); adding VM0051 or VM0047 means a YAML file and their checks, not a new
pipeline.
"""
from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fi_platform.storage import EsgProject, EvidenceItem

from esg_carbon import checks as ck
from esg_carbon import frameworks as fw

RISK_ORDER = {"high": 0, "unknown": 1, "review": 2, "low": 3}


@dataclass
class Providers:
    """Where checks get their numbers. None means Earth Engine; tests pass fakes."""
    forest_stats: Optional[ck.ForestStats] = None
    history_stats: Optional[Callable] = None
    woody_stats: Optional[Callable] = None
    s1_series: Optional[Callable] = None
    annual_index: Optional[Callable] = None
    benchmark_sampler: Optional[Callable] = None
    optical_series: Optional[Callable] = None
    fire_dates: Optional[Callable] = None
    climate_stats: Optional[Callable] = None


KIND = {"deforestation_free": "rs_check", "land_history": "rs_check", "woody_eligibility": "rs_check",
        "rice_water_regime": "rs_check", "stocking_index": "rs_check", "performance_benchmark": "calculation",
        "residue_burning": "rs_check", "climate_exposure": "rs_check", "climate_portfolio": "calculation"}
# Checks with one result for the whole project (stored with no parcel_id).
PROJECT_LEVEL = {"performance_benchmark", "climate_portfolio"}
# Run order: cheap record checks first, then one satellite request per check.
ORDER = ["geolocation", "production_period", "land_history", "woody_eligibility", "deforestation_free",
         "rice_water_regime", "residue_burning", "stocking_index", "performance_benchmark", "climate_exposure", "climate_portfolio"]
TITLES = {"geolocation": "Plot geolocation", "production_period": "Production period",
          "deforestation_free": "Deforestation-free since 31 Dec 2020", "land_history": "Land-use history",
          "woody_eligibility": "Pre-existing woody cover", "rice_water_regime": "Rice seasons and flooding (radar)",
          "stocking_index": "Stocking index series", "performance_benchmark": "Performance benchmark (VM0047 Appendix 1)",
          "residue_burning": "Crop-residue burning", "climate_exposure": "Climate hazard exposure",
          "climate_portfolio": "Portfolio climate exposure"}


def _item(project: EsgProject, framework: str, parcel_id: Optional[str], res: Dict[str, Any], actor: Optional[str]) -> EvidenceItem:
    return EvidenceItem(
        project_id=project.project_id, parcel_id=parcel_id, framework=framework, check=res["check"],
        requirement_ids=fw.requirements_for_check(framework, res["check"]), kind=KIND.get(res["check"], "record"),
        title=res.get("title") or TITLES.get(res["check"], res["check"]), verdict=res["verdict"],
        result={**res["result"], "risk": res["risk"]}, provenance=res.get("provenance") or {},
        limitation=res.get("limitation"), status=res["status"], created_by=actor)


def _polys(parcels) -> List[Tuple[str, dict]]:
    return [(p.parcel_id, p.geometry) for p in parcels if (p.geometry or {}).get("type") in ("Polygon", "MultiPolygon")]


def _pin_only(check: str, limitation: Optional[str] = None) -> Dict[str, Any]:
    return {"check": check, "title": TITLES.get(check, check), "verdict": "not_assessed", "risk": "unknown",
            "status": "requires_field",
            "result": {"summary": "Only a pin is recorded: draw or confirm the boundary to screen this plot."},
            "provenance": {"algorithm_version": ck.ALGORITHM_VERSION}, "limitation": limitation}


def _pairs(parcels, results: Dict[str, Dict[str, Any]], check: str, limitation: Optional[str] = None):
    return [(p, results.get(p.parcel_id) or _pin_only(check, limitation)) for p in parcels]


def _run_one(check: str, store, project: EsgProject, parcels, prov: "Providers", doc: Dict[str, Any]):
    """(parcel, result) pairs for one check."""
    from datetime import date as _date, timedelta as _td

    from esg_carbon import landcover, rice, stocking

    start = project.period_start
    if check == "geolocation":
        return [(p, ck.geolocation(p)) for p in parcels]
    if check == "production_period":
        return [(p, ck.production_period(p, store.states.latest(p.parcel_id))) for p in parcels]
    polys = _polys(parcels)
    if check == "deforestation_free":
        res = ck.deforestation(polys, stats=prov.forest_stats) if polys else {}
        return _pairs(parcels, res, check, ck.DEFORESTATION_LIMITATION)
    if check == "land_history":
        since = landcover.default_since_year(start, int(doc.get("lookback_years") or 10))
        res = landcover.land_history(polys, since, stats=prov.history_stats) if polys else {}
        return _pairs(parcels, res, check, landcover.HISTORY_LIMITATION)
    if check == "woody_eligibility":
        res = landcover.woody_eligibility(polys, stats=prov.woody_stats) if polys else {}
        return _pairs(parcels, res, check, landcover.WOODY_LIMITATION)
    if check == "rice_water_regime":
        end = min(project.period_end or _date.today(), _date.today())
        begin = (start or end) - _td(days=3 * 365)            # look-back of at least three years (§6)
        raw = rice.run(polys, begin, end, series=prov.s1_series) if polys else {}
        prov_doc = {"datasets": [{"id": "COPERNICUS/S1_GRD", "name": "Sentinel-1 GRD (IW, VV + VH)", "resolution_m": 10,
                                  "role": "flooding and canopy growth"}],
                    "window": [begin.isoformat(), end.isoformat()], "algorithm_version": rice.ALGORITHM_VERSION}
        res = {pid: {"check": check, "title": TITLES[check], **r, "provenance": prov_doc, "limitation": rice.LIMITATION}
               for pid, r in raw.items()}
        return _pairs(parcels, res, check, rice.LIMITATION)
    if check == "stocking_index":
        res = stocking.run(polys, (start or _date.today()).year, index=prov.annual_index) if polys else {}
        return _pairs(parcels, res, check, stocking.LIMITATION)
    if check == "climate_exposure":
        from esg_carbon import climate

        res = climate.run(polys, stats=prov.climate_stats) if polys else {}
        res = {pid: {"check": check, "title": TITLES[check], "limitation": climate.LIMITATION, **r} for pid, r in res.items()}
        return _pairs(parcels, res, check, climate.LIMITATION)
    if check == "climate_portfolio":
        from esg_carbon import climate

        latest = {e.parcel_id: e for e in store.esg_evidence.for_project(project.project_id, framework="climate_risk",
                                                                          check="climate_exposure")}
        rows = []
        for p in parcels:
            e = latest.get(p.parcel_id)
            if e is not None:
                rows.append({"district": p.lgd.district, "state": p.lgd.state, "area_ha": p.area_ha,
                             "index": e.result.get("index"), "level": e.result.get("level"),
                             "hazards": e.result.get("hazards")})
        res = climate.portfolio(rows)
        return [(None, {"check": check, "title": TITLES[check], "limitation": climate.LIMITATION,
                        "provenance": {"source": "per-farm climate exposure results of this project",
                                       "algorithm_version": ck.ALGORITHM_VERSION}, **res})]
    if check == "residue_burning":
        from esg_carbon import burning

        end = min(project.period_end or _date.today(), _date.today())
        anchor = start or end
        begin = anchor - _td(days=3 * 365)                     # same look-back as the rice check
        raw = burning.run(polys, begin, end, anchor, optical=prov.optical_series, fires=prov.fire_dates) if polys else {}
        prov_doc = {"datasets": [
            {"id": "COPERNICUS/S2_SR_HARMONIZED", "name": "Sentinel-2 surface reflectance", "resolution_m": 20,
             "role": "burn scars (NBR drop on bare fields)"},
            {"id": "FIRMS", "name": "NASA FIRMS active fire (MODIS/VIIRS)", "resolution_m": 1000,
             "role": "fire detections within 1 km"}],
            "window": [begin.isoformat(), end.isoformat()], "project_start": anchor.isoformat(),
            "thresholds": {"dnbr_min": burning.DNBR_MIN, "nbr_after_max": burning.NBR_AFTER_MAX,
                           "ndvi_after_max": burning.NDVI_AFTER_MAX, "fire_radius_m": burning.FIRE_RADIUS_M},
            "algorithm_version": ck.ALGORITHM_VERSION}
        res = {pid: {"check": check, "title": TITLES[check], **r, "provenance": prov_doc, "limitation": burning.LIMITATION}
               for pid, r in raw.items()}
        return _pairs(parcels, res, check, burning.LIMITATION)
    if check == "performance_benchmark":
        from esg_carbon import benchmark

        if not polys:
            return [(None, {**_pin_only(check, benchmark.LIMITATION),
                            "result": {"summary": "No plot boundaries: the benchmark needs drawn project areas."}})]
        return [(None, benchmark.run(polys, (start or _date.today()).year, sampler=prov.benchmark_sampler))]
    raise ValueError(f"unknown check {check}")


def run_checks(store, project: EsgProject, framework: str, parcels: List[Any], *,
               actor: Optional[str] = None, forest_stats: Optional[ck.ForestStats] = None,
               providers: Optional["Providers"] = None,
               progress: Callable[[str], None] = lambda m: None) -> List[EvidenceItem]:
    """Run every automatic check the framework names over the parcels; store one evidence item
    per parcel and check (superseding the previous run of the same check)."""
    if framework not in project.frameworks:
        raise ValueError(f"the project does not use {framework}")
    prov = providers or Providers()
    if forest_stats is not None:
        prov.forest_stats = forest_stats
    doc = fw.load(framework)
    names = {r.get("check") for r in fw.requirements(framework) if r.get("check")}
    stored: List[EvidenceItem] = []
    for check in [c for c in ORDER if c in names]:
        progress(f"{TITLES.get(check, check)}: {len(parcels)} plot(s)")
        for p, res in _run_one(check, store, project, parcels, prov, doc):
            res.setdefault("check", check)
            stored.append(store.esg_evidence.add_check(_item(project, framework, p.parcel_id if p else None, res, actor)))
    return stored


def requirement_matrix(store, project: EsgProject, framework: str) -> List[Dict[str, Any]]:
    """One row per requirement: what satellite data can do, what the evidence says, what is open."""
    evidence = store.esg_evidence.for_project(project.project_id, framework=framework)
    n_parcels = len(project.parcel_ids)
    rows = []
    for req in fw.requirements(framework):
        linked = [e for e in evidence if req["id"] in e.requirement_ids]
        auto = [e for e in linked if e.check == req.get("check")] if req.get("check") else []
        manual = [e for e in linked if e not in auto]
        risks = Counter((e.result or {}).get("risk", "unknown") for e in auto)
        team = (project.requirement_status or {}).get(req["id"]) or {}
        if req.get("check") in PROJECT_LEVEL:
            covered = n_parcels if auto else 0
            state = "not_run" if not auto else ("attention" if risks.get("unknown") or risks.get("high")
                                                 else "review" if risks.get("review") else "evidence_ready")
        elif req.get("check"):
            covered = len({e.parcel_id for e in auto})
            if not auto:
                state = "not_run"
            elif risks.get("high") or risks.get("unknown"):
                state = "attention"
            elif risks.get("review"):
                state = "review"
            elif covered < n_parcels:
                state = "partial"
            else:
                state = "evidence_ready"
        else:
            covered = None
            state = "evidence_attached" if manual else "open"
        if team.get("status") == "accepted_by_team":
            state = "accepted_by_team"
        rows.append({
            "id": req["id"], "ref": req.get("ref"), "title": req.get("title"), "text": req.get("text"),
            "rs": req.get("rs"), "check": req.get("check"), "evidence_types": req.get("evidence") or [],
            "field_task": req.get("field_task"), "state": state,
            "parcels_covered": covered, "parcels_total": n_parcels,
            "risk_counts": dict(risks), "attached": len(manual), "team": team,
        })
    return rows


def _boundary_status(store, parcel) -> Optional[Dict[str, Any]]:
    """S18: the plot's latest boundary check. A wrong boundary weakens every check on the plot."""
    repo = getattr(store, "boundary_checks", None)
    c = repo.latest(parcel.parcel_id) if repo is not None else None
    if c is None:
        return None
    return {"status": c.status, "review_stage": c.review_stage, "as_of": c.as_of.isoformat(),
            "decision": c.decision, "boundary_version": parcel.boundary_version}


def parcel_rows(store, project: EsgProject, framework: str, parcels: List[Any]) -> List[Dict[str, Any]]:
    """Per plot: every check's verdict and the worst risk, for the project's plot table and map."""
    evidence = store.esg_evidence.for_project(project.project_id, framework=framework)
    by_parcel: Dict[str, Dict[str, EvidenceItem]] = {}
    for e in evidence:
        if e.check and e.parcel_id:
            cur = by_parcel.setdefault(e.parcel_id, {}).get(e.check)
            if cur is None or e.created_at > cur.created_at:
                by_parcel[e.parcel_id][e.check] = e
    out = []
    for p in parcels:
        checks = by_parcel.get(p.parcel_id, {})
        risks = [(c.result or {}).get("risk", "unknown") for c in checks.values()]
        worst = min(risks, key=lambda r: RISK_ORDER.get(r, 1)) if risks else None
        out.append({
            "parcel_id": p.parcel_id, "name": p.external_ref or p.parcel_id, "area_ha": p.area_ha,
            "crop": p.declared_crop, "lgd": p.lgd.model_dump(exclude_none=True), "geometry": p.geometry,
            "risk": worst,
            "boundary": _boundary_status(store, p),
            "checks": {k: {"evidence_id": v.evidence_id, "verdict": v.verdict, "risk": (v.result or {}).get("risk"),
                           "summary": (v.result or {}).get("summary"), "status": v.status,
                           "created_at": v.created_at.isoformat()} for k, v in checks.items()},
        })
    return out


def pack(store, project: EsgProject, framework: str, parcels: List[Any]) -> Dict[str, Any]:
    """Everything a reviewer needs, in one document: never a compliance decision."""
    doc = fw.load(framework)
    evidence = store.esg_evidence.for_project(project.project_id, framework=framework)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "disclaimer": ("Prepared evidence for human and independent review. Zucarto does not certify, verify, "
                       "or decide compliance, and issues no credits."),
        "project": project.model_dump(mode="json", exclude={"requirement_status"}),
        "framework": {k: doc.get(k) for k in ("framework", "name", "version", "status", "cutoff_date", "note")},
        "requirements": requirement_matrix(store, project, framework),
        "plots": [{k: v for k, v in r.items() if k != "geometry"} for r in parcel_rows(store, project, framework, parcels)],
        "evidence": [e.model_dump(mode="json") for e in evidence],
    }


REGISTER_COLUMNS = ["evidence_id", "parcel_id", "plot", "framework", "requirements", "check", "kind", "title",
                    "verdict", "risk", "summary", "status", "reviewed_by", "review_note", "sources", "limitation",
                    "created_at"]


def register_csv(store, project: EsgProject, framework: str, parcels: List[Any]) -> str:
    names = {p.parcel_id: (p.external_ref or p.parcel_id) for p in parcels}
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=REGISTER_COLUMNS)
    w.writeheader()
    for e in store.esg_evidence.for_project(project.project_id, framework=framework):
        srcs = [d.get("id") or d.get("name") for d in (e.provenance or {}).get("datasets") or []] or \
            [(e.provenance or {}).get("source", "")]
        w.writerow({
            "evidence_id": e.evidence_id, "parcel_id": e.parcel_id or "", "plot": names.get(e.parcel_id or "", ""),
            "framework": e.framework, "requirements": " ".join(e.requirement_ids), "check": e.check or "",
            "kind": e.kind, "title": e.title, "verdict": e.verdict or "", "risk": (e.result or {}).get("risk", ""),
            "summary": (e.result or {}).get("summary", ""), "status": e.status, "reviewed_by": e.reviewed_by or "",
            "review_note": e.review_note or "", "sources": "; ".join(s for s in srcs if s),
            "limitation": e.limitation or "", "created_at": e.created_at.isoformat(),
        })
    return buf.getvalue()


def _round_coords(c, nd=6):
    if isinstance(c, (list, tuple)) and c and isinstance(c[0], (int, float)):
        return [round(float(v), nd) for v in c]
    return [_round_coords(x, nd) for x in c]


def geolocation_geojson(project: EsgProject, parcels: List[Any]) -> Dict[str, Any]:
    """Plot geolocations for a due-diligence statement: WGS84, six decimals, area and country.
    Property names are descriptive; map them to the EU information system's current GeoJSON
    format when filing."""
    feats = []
    for p in parcels:
        g = p.geometry or {}
        if not g.get("coordinates"):
            continue
        lgd = p.lgd.model_dump(exclude_none=True)
        feats.append({"type": "Feature",
                      "geometry": {"type": g["type"], "coordinates": _round_coords(g["coordinates"])},
                      "properties": {"plot_id": p.parcel_id, "plot_name": p.external_ref, "area_ha": p.area_ha,
                                     "country": "IN", "region": ", ".join(v for v in (lgd.get("village"), lgd.get("district"), lgd.get("state")) if v),
                                     "commodity": project.commodity, "production_from": str(p.declared_sowing or ""),
                                     "production_to": str(p.declared_harvest or "")}})
    return {"type": "FeatureCollection", "name": project.name, "features": feats}


# ------------------------------------------------------------------ project boundary
MAX_BOUNDARY_HA = 5_000_000.0        # 50,000 km2: larger is a mistake (a state outline), not a project


def boundary_area_ha(geometry: Dict[str, Any]) -> float:
    """Geodesic area of a GeoJSON Polygon / MultiPolygon in hectares (holes subtracted)."""
    from pyproj import Geod
    from shapely.geometry import shape

    area, _ = Geod(ellps="WGS84").geometry_area_perimeter(shape(geometry))
    return abs(area) / 10_000.0


def clean_boundary(geometry: Dict[str, Any]) -> Tuple[Dict[str, Any], float]:
    """A valid project outline and its area: Polygon / MultiPolygon only, repaired when
    self-intersecting, longitude/latitude in range, and not absurdly large."""
    from shapely.geometry import mapping, shape
    from shapely.validation import make_valid

    from fi_platform.storage import normalize_geometry

    g = normalize_geometry(geometry)
    if g["type"] not in ("Polygon", "MultiPolygon"):
        raise ValueError("a project boundary must be a Polygon or MultiPolygon")
    geom = shape(g)
    minx, miny, maxx, maxy = geom.bounds
    if not (-180 <= minx <= maxx <= 180 and -90 <= miny <= maxy <= 90):
        raise ValueError("boundary coordinates must be longitude, latitude (WGS84)")
    if not geom.is_valid:
        geom = make_valid(geom)
        polys = [p for p in getattr(geom, "geoms", [geom]) if p.geom_type in ("Polygon", "MultiPolygon")]
        if not polys:
            raise ValueError("the boundary has no area")
        from shapely.ops import unary_union

        geom = unary_union(polys)
    if geom.is_empty or geom.area == 0:
        raise ValueError("the boundary has no area")
    out = mapping(geom)
    out = {"type": out["type"], "coordinates": _round_coords(out["coordinates"])}
    ha = boundary_area_ha(out)
    if ha > MAX_BOUNDARY_HA:
        raise ValueError(f"the boundary covers {ha:,.0f} ha; draw the project area, not a whole region")
    return out, round(ha, 2)


def farms_outline(parcels: List[Any]) -> Optional[Dict[str, Any]]:
    """The union of the project's farm boundaries (pins are skipped), or None."""
    from shapely.geometry import mapping, shape
    from shapely.ops import unary_union

    shapes = [shape(p.geometry) for p in parcels
              if (p.geometry or {}).get("type") in ("Polygon", "MultiPolygon")]
    if not shapes:
        return None
    u = unary_union([s.buffer(0) for s in shapes])
    return {"type": u.geom_type, "coordinates": mapping(u)["coordinates"]}


def farms_outside(boundary: Optional[Dict[str, Any]], parcels: List[Any]) -> List[str]:
    """Project farms whose centre lies outside the project boundary."""
    if not boundary:
        return []
    from shapely.geometry import shape

    area = shape(boundary).buffer(1e-6)
    out = []
    for p in parcels:
        g = p.geometry or {}
        if not g.get("coordinates"):
            continue
        if not area.contains(shape(g).representative_point()):
            out.append(p.parcel_id)
    return out


def boundary_geojson(project: EsgProject, parcels: List[Any]) -> Dict[str, Any]:
    """The project outline and its farms as one FeatureCollection (WGS84, six decimals)."""
    feats = []
    if project.boundary:
        feats.append({"type": "Feature", "geometry": project.boundary,
                      "properties": {"kind": "project_boundary", "project_id": project.project_id,
                                     "name": project.name, "area_ha": project.boundary_area_ha,
                                     "source": project.boundary_source}})
    for f in geolocation_geojson(project, parcels)["features"]:
        f["properties"] = {"kind": "farm", **f["properties"]}
        feats.append(f)
    return {"type": "FeatureCollection", "name": project.name, "features": feats}
