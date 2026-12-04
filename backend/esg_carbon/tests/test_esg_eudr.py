"""ESG & Carbon foundation and the EUDR checks (offline: memory storage, fake forest statistics)."""
from __future__ import annotations

import asyncio
import json
from datetime import date

import pytest
from fastapi import FastAPI
from shapely.geometry import box, mapping

from fi_platform.storage import EsgProject, Parcel, memory_storage

from esg_carbon import api as esg_api
from esg_carbon import checks as ck
from esg_carbon import frameworks as fw
from esg_carbon import service

DEG = 1 / 111_320.0


def _poly(x0, side_m=80, y0=22.3):
    return mapping(box(x0, y0, x0 + side_m * DEG, y0 + side_m * DEG))


def _parcel(ref, x0, **kw):
    base = dict(geometry=_poly(x0), external_ref=ref, area_ha=0.64, declared_crop="Coffee",
                declared_sowing=date(2025, 6, 1), declared_harvest=date(2026, 1, 15),
                lgd={"state": "Karnataka", "district": "Kodagu"})
    base.update(kw)
    return Parcel(**base)


def fake_stats(table):
    """ForestStats from {parcel_id: (plot_ha, forest2020_ha, loss_after_ha)}."""
    def stats(items):
        out = {"_datasets": [{"id": "JRC/GFC2020/V2"}, {"id": "UMD/hansen/global_forest_change_2024_v1_12"}]}
        for pid, _g in items:
            if pid in table:
                plot, forest, loss = table[pid]
                out[pid] = {"plot_ha": plot, "forest2020_ha": forest, "loss_after_ha": loss,
                            "loss_by_year": {"2022": loss} if loss else {}}
        return out
    return stats


# ------------------------------------------------------------------ framework data
def test_eudr_checklist_loads_with_valid_rs_levels_and_checks():
    doc = fw.load("eudr")
    assert doc["cutoff_date"] == "2020-12-31"
    ids = [r["id"] for r in doc["requirements"]]
    assert {"EUDR-GEO", "EUDR-DF", "EUDR-PERIOD", "EUDR-LEGAL", "EUDR-DDS"} <= set(ids)
    listed = {f["framework"]: f for f in fw.available()}
    assert listed["eudr"]["checks"] == ["deforestation_free", "geolocation", "production_period"]
    # every requirement satellites cannot settle tells the team what to do instead
    assert all(r.get("field_task") for r in doc["requirements"] if r["rs"] == "no")


# ------------------------------------------------------------------ checks
@pytest.mark.parametrize("plot,forest,loss,verdict,risk", [
    (1.0, 0.0, 0.0, "no_forest_at_cutoff", "low"),
    (1.0, 0.05, 0.0, "no_forest_at_cutoff", "low"),          # under the 10% forest screen
    (1.0, 0.6, 0.0, "forest_at_cutoff", "review"),
    (1.0, 0.6, 0.3, "deforestation_signal", "high"),
    (1.0, 0.0, 0.3, "tree_loss_after_cutoff", "review"),      # orchard felling or map error
    (1.0, 0.6, 0.01, "forest_at_cutoff", "review"),           # loss below 0.05 ha is noise
])
def test_forest_screen_verdicts(plot, forest, loss, verdict, risk):
    v, r, status, summary = ck.classify_forest(plot, forest, loss)
    assert (v, r) == (verdict, risk) and summary
    assert status != "accepted_by_team"                       # software never accepts evidence itself


def test_geolocation_needs_a_polygon_above_four_hectares():
    big_pin = _parcel("pin", 75.0, geometry={"type": "Point", "coordinates": [75.123456, 12.123456]}, area_ha=6.0)
    assert ck.geolocation(big_pin)["verdict"] == "needs_polygon"
    small_poly = _parcel("poly", 75.0)
    out = ck.geolocation(small_poly)
    assert out["verdict"] == "complete" and out["result"]["region"]["district"] == "Kodagu"


def test_deforestation_failure_is_reported_as_not_assessed():
    def broken(_items):
        raise RuntimeError("earth engine down")
    out = ck.deforestation([("p1", _poly(75.0))], stats=broken)
    assert out["p1"]["verdict"] == "not_assessed" and "earth engine down" in out["p1"]["result"]["summary"]


# ------------------------------------------------------------------ service: checks -> evidence -> matrix -> pack
def _world():
    store = memory_storage()
    clean = store.parcels.put(_parcel("estate-a", 75.00))
    cleared = store.parcels.put(_parcel("estate-b", 75.01))
    pin = store.parcels.put(_parcel("estate-c", 75.02, geometry={"type": "Point", "coordinates": [75.02, 12.1]},
                                    boundary_confirmed=False, status="pending_boundary", source="delineation_suggested"))
    project = store.esg_projects.put(EsgProject(name="Kodagu coffee", frameworks=["eudr"], commodity="coffee",
                                                parcel_ids=[clean.parcel_id, cleared.parcel_id, pin.parcel_id]))
    stats = fake_stats({clean.parcel_id: (0.64, 0.0, 0.0), cleared.parcel_id: (0.64, 0.5, 0.2)})
    return store, project, (clean, cleared, pin), stats


def test_checks_become_evidence_and_feed_the_requirement_matrix():
    store, project, parcels, stats = _world()
    clean, cleared, pin = parcels
    items = service.run_checks(store, project, "eudr", list(parcels), actor="exec@x.in", forest_stats=stats)
    assert len(items) == 9                                   # 3 checks x 3 plots
    df = {e.parcel_id: e for e in items if e.check == "deforestation_free"}
    assert df[clean.parcel_id].verdict == "no_forest_at_cutoff"
    assert df[cleared.parcel_id].verdict == "deforestation_signal" and df[cleared.parcel_id].status == "requires_field"
    assert df[pin.parcel_id].verdict == "not_assessed"        # a pin cannot be screened
    assert df[clean.parcel_id].provenance["datasets"][0]["id"] == "JRC/GFC2020/V2"
    assert df[clean.parcel_id].limitation and "not a legal determination" in df[clean.parcel_id].limitation

    matrix = {r["id"]: r for r in service.requirement_matrix(store, project, "eudr")}
    assert matrix["EUDR-DF"]["state"] == "attention" and matrix["EUDR-DF"]["risk_counts"]["high"] == 1
    assert matrix["EUDR-LEGAL"]["state"] == "open" and matrix["EUDR-LEGAL"]["rs"] == "no"

    rows = {r["parcel_id"]: r for r in service.parcel_rows(store, project, "eudr", list(parcels))}
    assert rows[clean.parcel_id]["risk"] == "low" and rows[cleared.parcel_id]["risk"] == "high"

    # a re-run supersedes, it does not duplicate
    service.run_checks(store, project, "eudr", list(parcels), forest_stats=stats)
    assert len(store.esg_evidence.for_project(project.project_id)) == 9

    pack = service.pack(store, project, "eudr", list(parcels))
    assert "does not certify" in pack["disclaimer"] and len(pack["plots"]) == 3
    csv_text = service.register_csv(store, project, "eudr", list(parcels))
    assert csv_text.splitlines()[0].startswith("evidence_id,parcel_id,plot")
    assert "JRC/GFC2020/V2" in csv_text
    gj = service.geolocation_geojson(project, list(parcels))
    ring = gj["features"][0]["geometry"]["coordinates"][0]
    assert len(gj["features"]) == 3 and all(len(repr(v).split(".")[1]) <= 6 for pt in ring for v in pt)


# ------------------------------------------------------------------ API with organisation scope (no httpx)
def _asgi(app, method, path, body=None, headers=None):
    raw = json.dumps(body).encode() if body is not None else b""
    hdrs = [(b"content-type", b"application/json")] + [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    path_only, _, query = path.partition("?")
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path_only, "raw_path": path_only.encode(), "query_string": query.encode(), "headers": hdrs,
             "server": ("test", 80), "client": ("test", 1), "root_path": ""}
    out = {"status": None, "body": b""}
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    asyncio.run(app(scope, receive, send))
    try:
        return out["status"], json.loads(out["body"]) if out["body"] else None
    except ValueError:
        return out["status"], out["body"].decode()


HEAD_A = {"X-Actor": "head@a.in", "X-Actor-Org": "org_a", "X-Scope-Org": "org_a"}
EXEC_A = {"X-Actor": "exec@a.in", "X-Actor-Org": "org_a", "X-Scope-Org": "org_a", "X-Scope-User": "exec@a.in"}
HEAD_B = {"X-Actor": "head@b.in", "X-Actor-Org": "org_b", "X-Scope-Org": "org_b"}


def test_api_projects_follow_the_organisation_rule_and_run_checks():
    store = memory_storage()
    mine = store.parcels.put(_parcel("a-1", 75.00, org_id="org_a", registered_by="exec@a.in"))
    theirs = store.parcels.put(_parcel("b-1", 75.01, org_id="org_b", registered_by="head@b.in"))
    app = FastAPI()
    app.include_router(esg_api.router)
    app.dependency_overrides[esg_api.get_storage] = lambda: store
    app.dependency_overrides[esg_api.get_forest_stats] = lambda: fake_stats({mine.parcel_id: (0.64, 0.0, 0.0)})

    # another organisation's plot cannot be put in a project
    st, _ = _asgi(app, "POST", "/v1/esg/projects", {"name": "x", "frameworks": ["eudr"], "parcel_ids": [theirs.parcel_id]}, EXEC_A)
    assert st == 422
    st, created = _asgi(app, "POST", "/v1/esg/projects",
                        {"name": "Kodagu coffee", "frameworks": ["eudr"], "parcel_ids": [mine.parcel_id], "commodity": "coffee"}, EXEC_A)
    assert st == 201 and created["org_id"] == "org_a" and created["created_by"] == "exec@a.in"
    pid = created["project_id"]

    assert [p["project_id"] for p in _asgi(app, "GET", "/v1/esg/projects", headers=HEAD_A)[1]["projects"]] == [pid]
    assert _asgi(app, "GET", "/v1/esg/projects", headers=HEAD_B)[1]["projects"] == []
    assert _asgi(app, "GET", f"/v1/esg/projects/{pid}", headers=HEAD_B)[0] == 404

    st, run = _asgi(app, "POST", f"/v1/esg/projects/{pid}/checks", {"framework": "eudr"}, EXEC_A)
    assert st == 202                                         # background task ran inside the request cycle
    assert _asgi(app, "GET", f"/v1/esg/runs/{run['run_id']}", headers=EXEC_A)[1]["status"] == "done"
    detail = _asgi(app, "GET", f"/v1/esg/projects/{pid}", headers=HEAD_A)[1]
    plots = detail["by_framework"]["eudr"]["plots"]
    assert plots[0]["checks"]["deforestation_free"]["verdict"] == "no_forest_at_cutoff"

    # the team records a land record and reviews a check; never set by the software itself
    st, ev = _asgi(app, "POST", f"/v1/esg/projects/{pid}/evidence",
                   {"framework": "eudr", "requirement_ids": ["EUDR-LEGAL"], "parcel_id": mine.parcel_id,
                    "title": "RoR extract", "reference": "RoR/2025/114"}, EXEC_A)
    assert st == 201 and ev["status"] == "available_unreviewed"
    st, reviewed = _asgi(app, "PATCH", f"/v1/esg/evidence/{ev['evidence_id']}", {"status": "accepted_by_team", "note": "ok"}, HEAD_A)
    assert st == 200 and reviewed["reviewed_by"] == "head@a.in"
    st, csv_text = _asgi(app, "GET", f"/v1/esg/projects/{pid}/pack?framework=eudr&format=csv", headers=HEAD_A)
    assert st == 200 and "RoR extract" in csv_text


def test_project_boundary_drawn_from_farms_checked_and_exported():
    store = memory_storage()
    inside = store.parcels.put(_parcel("in-1", 75.000, org_id="org_a", registered_by="head@a.in"))
    outside = store.parcels.put(_parcel("out-1", 75.050, org_id="org_a", registered_by="head@a.in"))
    app = FastAPI()
    app.include_router(esg_api.router)
    app.dependency_overrides[esg_api.get_storage] = lambda: store
    area = mapping(box(74.999, 22.299, 75.002, 22.302))           # ~330 m square around the first farm

    st, created = _asgi(app, "POST", "/v1/esg/projects",
                        {"name": "Estate", "frameworks": ["eudr"], "parcel_ids": [inside.parcel_id, outside.parcel_id],
                         "boundary": area, "boundary_source": "uploaded"}, HEAD_A)
    assert st == 201 and created["boundary_source"] == "uploaded"
    assert 9 < created["boundary_area_ha"] < 12
    pid = created["project_id"]
    detail = _asgi(app, "GET", f"/v1/esg/projects/{pid}", headers=HEAD_A)[1]
    assert detail["plots_outside_boundary"] == [outside.parcel_id]

    # a point, or a whole region, is not a project boundary
    assert _asgi(app, "PATCH", f"/v1/esg/projects/{pid}", {"boundary": {"type": "Point", "coordinates": [75, 22]}}, HEAD_A)[0] == 422
    huge = mapping(box(68, 8, 97, 35))
    assert _asgi(app, "PATCH", f"/v1/esg/projects/{pid}", {"boundary": huge}, HEAD_A)[0] == 422

    st, from_farms = _asgi(app, "POST", f"/v1/esg/projects/{pid}/boundary/from-farms", headers=HEAD_A)
    assert st == 200 and from_farms["boundary_source"] == "farms" and from_farms["boundary"]["type"] == "MultiPolygon"
    import math
    one_farm_ha = 80 * 80 * math.cos(math.radians(22.3)) / 10_000   # _poly squares are narrower in longitude
    assert abs(from_farms["boundary_area_ha"] - 2 * one_farm_ha) < 0.02
    assert _asgi(app, "GET", f"/v1/esg/projects/{pid}", headers=HEAD_A)[1]["plots_outside_boundary"] == []

    gj = _asgi(app, "GET", f"/v1/esg/projects/{pid}/boundary.geojson", headers=HEAD_A)[1]
    kinds = [f["properties"]["kind"] for f in gj["features"]]
    assert kinds == ["project_boundary", "farm", "farm"]

    cleared = _asgi(app, "DELETE", f"/v1/esg/projects/{pid}/boundary", headers=HEAD_A)[1]
    assert cleared["boundary"] is None and cleared["boundary_area_ha"] is None
