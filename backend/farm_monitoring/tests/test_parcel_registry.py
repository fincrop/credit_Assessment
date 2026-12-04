"""WP5: Field Registry and POST /v1/parcels (offline: memory storage, fake satellite checks)."""
from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException, Response
from shapely.geometry import box, mapping

from fi_platform.storage import Conflict, memory_storage

from farm_monitoring import api as parcels_api
from farm_monitoring.registry.backfill import backfill, external_ref
from farm_monitoring.registry.service import (RegistrationError, RegistrationRequest, confirm_boundary, pixel_class,
                              register_parcel, verify_parcel)

DEG = 1 / 111_320.0
X0, Y0 = 70.80, 22.30
RAJKOT = {"state": "Gujarat", "district": "Rajkot", "taluka": "Gondal", "village": "Bandra"}


def _square(side_m, x0=X0, y0=Y0):
    return mapping(box(x0, y0, x0 + side_m * DEG, y0 + side_m * DEG))


VIABLE_PLOT = _square(80)         # ~0.64 ha
MARGINAL_PLOT = _square(45)       # ~0.2 ha (~20 px): above the hard floor, below "reliable"
TINY_PLOT = _square(8)            # ~0.006 ha: under the hard pixel floor


def _lc(outcome):
    calls = []

    def check(geometry, area_ha):
        calls.append(area_ha)
        return {"outcome": outcome, "class": "CROPLAND" if outcome != "reject" else "WATER",
                "confidence": 0.8, "reason": f"test {outcome}", "gate_version": "t"}

    check.calls = calls
    return check


def _req(geometry=VIABLE_PLOT, **kw):
    base = dict(external_ref="AB-1", geometry=geometry, area_ha=0.64, lgd=RAJKOT, declared_crop="Cotton")
    base.update(kw)
    return RegistrationRequest(**base)


# ------------------------------------------------------------------ the three outcomes the brief names
def test_viable_parcel_is_active_with_a_field_map_budget():
    store = memory_storage()
    res = register_parcel(_req(), store, land_cover=_lc("pass"))
    p = res.parcel
    assert res.created and p.status == "active" and p.parcel_id.startswith("pcl_")
    assert p.verdicts["viability"]["outcome"] == "viable"
    assert p.pixel_class == "field_map" and p.verdicts["pixel_budget"]["health_score"] is True
    assert p.verdicts["land_cover"]["outcome"] == "pass"
    assert p.verdicts["lgd"]["tagged"] and p.verdicts["lgd"]["level"] == "village"
    assert store.parcels.in_place({"district": "Rajkot"})[0].parcel_id == p.parcel_id


def test_marginal_parcel_is_kept_but_village_context_only():
    p = register_parcel(_req(MARGINAL_PLOT, area_ha=0.2), memory_storage()).parcel
    assert p.status == "active" and p.verdicts["viability"]["outcome"] == "marginal"
    assert p.pixel_class == "village_context" and p.verdicts["pixel_budget"]["health_score"] is False


def test_rejected_parcels_are_stored_but_never_monitored():
    store = memory_storage()
    tiny = register_parcel(_req(TINY_PLOT, area_ha=0.006, external_ref="tiny"), store).parcel
    assert tiny.status == "rejected" and tiny.verdicts["viability"]["outcome"] == "not_viable"
    lake = register_parcel(_req(external_ref="lake"), store, land_cover=_lc("reject")).parcel
    assert lake.status == "rejected" and lake.verdicts["land_cover"]["class"] == "WATER"
    assert store.parcels.in_place({"district": "Rajkot"}) == []


def test_flagged_land_cover_stays_active_with_the_flag():
    p = register_parcel(_req(), memory_storage(), land_cover=_lc("flag")).parcel
    assert p.status == "active" and p.verdicts["land_cover"]["outcome"] == "flag"


def test_land_cover_is_pending_until_verified_and_an_outage_never_loses_the_parcel():
    store = memory_storage()
    p = register_parcel(_req(), store).parcel
    assert p.verdicts["land_cover"]["outcome"] == "pending"

    def broken(geometry, area):
        raise RuntimeError("Earth Engine down")

    p = verify_parcel(p.parcel_id, store, broken)
    assert p.status == "active" and p.verdicts["land_cover"]["outcome"] == "error"
    p = verify_parcel(p.parcel_id, store, _lc("pass"))
    assert p.verdicts["land_cover"]["outcome"] == "pass"


# ------------------------------------------------------------------ idempotency
def test_same_request_returns_the_same_parcel():
    store, lc = memory_storage(), _lc("pass")
    first = register_parcel(_req(), store, land_cover=lc)
    again = register_parcel(_req(), store, land_cover=lc)
    assert not again.created and again.parcel.parcel_id == first.parcel.parcel_id
    assert len(lc.calls) == 1                                       # no second satellite pull


def test_same_ref_with_a_different_boundary_is_a_conflict():
    store = memory_storage()
    register_parcel(_req(), store)
    with pytest.raises(Conflict):
        register_parcel(_req(_square(90)), store)
    register_parcel(_req(_square(90), external_ref="AB-2"), store)
    register_parcel(_req(tenant="other-tenant"), store)            # refs are per tenant


# ------------------------------------------------------------------ pins (decision 4.4)
def test_pin_gets_an_unconfirmed_suggestion_and_is_not_monitored():
    store = memory_storage()
    seen = []

    def suggester(lat, lon, area):
        seen.append((lat, lon, area))
        return VIABLE_PLOT

    p = register_parcel(RegistrationRequest(external_ref="pin-1", pin={"lat": Y0 + 1e-4, "lon": X0 + 1e-4},
                                            area_ha=0.6, lgd=RAJKOT), store,
                        land_cover=_lc("pass"), suggest_boundary=suggester).parcel
    assert seen and p.status == "pending_boundary" and not p.boundary_confirmed
    assert p.source == "delineation_suggested" and p.geometry["type"] == "Polygon"
    assert "land_cover" in p.verdicts and p.verdicts["land_cover"]["outcome"] == "pending"
    assert store.parcels.in_place(RAJKOT) == []

    confirmed = confirm_boundary(p.parcel_id, store, confirmed_by="farmer", land_cover=_lc("pass"))
    assert confirmed.status == "active" and confirmed.boundary_confirmed and confirmed.source == "farmer"
    assert confirmed.verdicts["boundary"]["suggested"] and not confirmed.verdicts["boundary"]["redrawn"]
    assert store.parcels.in_place(RAJKOT)[0].parcel_id == p.parcel_id


def test_pin_without_suggestion_stays_a_point_until_drawn():
    store = memory_storage()
    p = register_parcel(RegistrationRequest(pin={"lat": Y0, "lon": X0}, area_ha=0.5), store,
                        suggest_boundary=lambda *a: None).parcel
    assert p.geometry["type"] == "Point" and p.status == "pending_boundary"
    with pytest.raises(RegistrationError):
        confirm_boundary(p.parcel_id, store)                         # a point cannot be confirmed
    drawn = confirm_boundary(p.parcel_id, store, geometry=VIABLE_PLOT, confirmed_by="dealer")
    assert drawn.status == "active" and drawn.source == "dealer" and drawn.verdicts["boundary"]["redrawn"]


@pytest.mark.parametrize("bad", [
    RegistrationRequest(),                                           # nothing
    RegistrationRequest(pin={"lat": 22.3, "lon": 70.8}),             # pin without area
    RegistrationRequest(pin={"lat": 99, "lon": 70.8}, area_ha=1),    # impossible pin
    RegistrationRequest(geometry={"type": "LineString", "coordinates": [[0, 0], [1, 1]]}),
])
def test_unusable_requests_are_refused(bad):
    with pytest.raises(RegistrationError):
        register_parcel(bad, memory_storage())


def test_pixel_classes():
    assert pixel_class(0.2, 25, "viable") == "village_context"       # under 0.3 ha
    assert pixel_class(0.5, 5, "viable") == "village_context"        # under 8 interior pixels
    assert pixel_class(0.5, 25, "marginal") == "village_context"
    assert pixel_class(0.5, 25, "viable") == "field_scalar"
    assert pixel_class(0.5, 30, "viable") == "field_map"


# ------------------------------------------------------------------ plot_key backfill
def test_backfill_promotes_plot_keys_and_is_idempotent():
    store = memory_storage()
    docs = [{"farmer_id": "F1", "state": "Gujarat", "district": "Rajkot",
             "farms": [{"farm_id": "S-12", "geometry": VIABLE_PLOT, "area_ha": 0.64, "primary_crop": "Cotton"},
                       {"survey_number": "44", "centroid": {"lat": Y0, "lon": X0}, "area_ha": 0.5},
                       {"survey_number": "45"}]},
            {"farms": []}]
    first = backfill(docs, store)
    assert first["registered"] == 2 and first["skipped_no_location"] == 1 and first["skipped_no_farmer_id"] == 1
    assert first["status_active"] == 1 and first["status_pending_boundary"] == 1
    p = store.parcels.by_external_ref("default", external_ref("F1", "S-12"))
    assert p.source == "agristack" and p.lgd.district == "Rajkot" and p.declared_crop == "Cotton"
    again = backfill(docs, store)
    assert again["already_registered"] == 2 and "registered" not in again
    assert backfill(docs, memory_storage(), dry_run=True)["would_register"] == 2


# ------------------------------------------------------------------ endpoints (called directly)
def _create(store, body, verify=False, tenant=None, suggester=None):
    resp = Response()
    resp.status_code = None                      # as FastAPI injects it: the route default applies
    out = parcels_api.create_parcel(parcels_api.ParcelIn(**body), resp, verify=verify, x_tenant=tenant,
                                    store=store, land_cover=_lc("pass"),
                                    suggester=suggester or (lambda lat, lon, area: None))
    return resp.status_code or 201, out


def test_endpoint_create_is_idempotent_and_tenant_scoped():
    store = memory_storage()
    body = {"external_ref": "AB-1", "geometry": VIABLE_PLOT, "area_ha": 0.64, **RAJKOT}
    s1, r1 = _create(store, body)
    assert s1 == 201 and r1["status"] == "active" and r1["verdicts"]["land_cover"]["outcome"] == "pending"
    s2, r2 = _create(store, body)
    assert s2 == 200 and r2["parcel_id"] == r1["parcel_id"] and r2["created"] is False
    with pytest.raises(HTTPException) as e:
        _create(store, {**body, "geometry": _square(90)})
    assert e.value.status_code == 409
    pid = r1["parcel_id"]
    assert parcels_api.read_parcel(pid, x_tenant=None, store=store)["lgd"]["district"] == "Rajkot"
    with pytest.raises(HTTPException) as e:
        parcels_api.read_parcel(pid, x_tenant="other", store=store)
    assert e.value.status_code == 404


def test_endpoint_verify_confirm_and_errors():
    store = memory_storage()
    _, r = _create(store, {"geometry": VIABLE_PLOT, "area_ha": 0.64}, verify=True)
    assert r["verdicts"]["land_cover"]["outcome"] == "pass"
    with pytest.raises(HTTPException) as e:
        _create(store, {"pin": {"lat": Y0, "lon": X0}})
    assert e.value.status_code == 422
    _, pin = _create(store, {"pin": {"lat": Y0, "lon": X0}, "area_ha": 0.5})
    assert pin["status"] == "pending_boundary"
    with pytest.raises(HTTPException) as e:
        parcels_api.verify_parcel_land_cover(pin["parcel_id"], x_tenant=None, store=store, land_cover=_lc("pass"))
    assert e.value.status_code == 422
    done = parcels_api.confirm_parcel_boundary(pin["parcel_id"], parcels_api.ConfirmIn(geometry=VIABLE_PLOT),
                                               x_tenant=None, store=store)
    assert done["status"] == "active"
    out = parcels_api.verify_parcel_land_cover(pin["parcel_id"], x_tenant=None, store=store, land_cover=_lc("pass"))
    assert out["verdicts"]["land_cover"]["outcome"] == "pass"


def test_http_routes_are_mounted_behind_the_service_key(monkeypatch):
    """Full HTTP round trip; needs httpx (not in the conda env today)."""
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    store = memory_storage()
    app = FastAPI()
    app.include_router(parcels_api.router)
    app.dependency_overrides[parcels_api.get_storage] = lambda: store
    app.dependency_overrides[parcels_api.get_land_cover] = lambda: _lc("pass")
    app.dependency_overrides[parcels_api.get_suggester] = lambda: (lambda lat, lon, area: None)
    c = TestClient(app)
    r = c.post("/v1/parcels", json={"external_ref": "x", "geometry": VIABLE_PLOT, "area_ha": 0.64})
    assert r.status_code == 201 and c.post("/v1/parcels", json={"external_ref": "x", "geometry": VIABLE_PLOT,
                                                                 "area_ha": 0.64}).status_code == 200


def test_app_mounts_the_parcel_routes():
    import ast
    from pathlib import Path

    src = (Path(parcels_api.__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")   # the gateway
    assert "app.include_router(farm_monitoring_router, dependencies=[Depends(verify_service_key)])" in src
    ast.parse(src)


# ------------------------------------------------------------------ organisations (who sees which parcel)
def _asgi(app, method, path, body=None, headers=None):
    """One request through the ASGI app without httpx: proves the scope headers reach the endpoint."""
    import asyncio
    import json as _json

    raw = _json.dumps(body).encode() if body is not None else b""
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
    return out["status"], (_json.loads(out["body"]) if out["body"] else None)


def _org_app(store):
    app = FastAPI()
    app.include_router(parcels_api.router)
    app.include_router(parcels_api.status_router)
    app.dependency_overrides[parcels_api.get_storage] = lambda: store
    app.dependency_overrides[parcels_api.get_land_cover] = lambda: _lc("pass")
    app.dependency_overrides[parcels_api.get_suggester] = lambda: (lambda lat, lon, area: None)
    return app


EXEC_A = {"X-Actor": "exec.a@bank.in", "X-Actor-Org": "org_bank", "X-Scope-Org": "org_bank", "X-Scope-User": "exec.a@bank.in"}
EXEC_B = {"X-Actor": "exec.b@bank.in", "X-Actor-Org": "org_bank", "X-Scope-Org": "org_bank", "X-Scope-User": "exec.b@bank.in"}
HEAD = {"X-Actor": "head@bank.in", "X-Actor-Org": "org_bank", "X-Scope-Org": "org_bank"}
OTHER_ORG = {"X-Actor": "head@agri.in", "X-Actor-Org": "org_agri", "X-Scope-Org": "org_agri"}


def test_executives_see_their_own_parcels_and_the_head_sees_the_organisation():
    store = memory_storage()
    app = _org_app(store)
    st, a = _asgi(app, "POST", "/v1/parcels", {"external_ref": "a-1", "geometry": VIABLE_PLOT, "area_ha": 0.64}, EXEC_A)
    assert st == 201
    st, b = _asgi(app, "POST", "/v1/parcels", {"external_ref": "b-1", "geometry": _square(80, x0=X0 + 0.01), "area_ha": 0.64}, EXEC_B)
    assert st == 201
    stored = store.parcels.get(a["parcel_id"])
    assert stored.org_id == "org_bank" and stored.registered_by == "exec.a@bank.in"

    refs = lambda h: sorted(p["external_ref"] for p in _asgi(app, "GET", "/v1/parcels", headers=h)[1]["parcels"])  # noqa: E731
    assert refs(EXEC_A) == ["a-1"]
    assert refs(EXEC_B) == ["b-1"]
    assert refs(HEAD) == ["a-1", "b-1"]
    assert refs(OTHER_ORG) == []
    assert refs({}) == ["a-1", "b-1"]                                   # Super Admin: no scope headers

    assert _asgi(app, "GET", f"/v1/parcels/{a['parcel_id']}", headers=EXEC_B)[0] == 404
    assert _asgi(app, "GET", f"/v1/parcels/{a['parcel_id']}", headers=OTHER_ORG)[0] == 404
    assert _asgi(app, "GET", f"/v1/parcels/{a['parcel_id']}", headers=HEAD)[0] == 200


def test_a_name_taken_by_another_organisation_is_refused_without_revealing_it():
    store = memory_storage()
    app = _org_app(store)
    _asgi(app, "POST", "/v1/parcels", {"external_ref": "same", "geometry": VIABLE_PLOT, "area_ha": 0.64}, EXEC_A)
    st, body = _asgi(app, "POST", "/v1/parcels", {"external_ref": "same", "geometry": VIABLE_PLOT, "area_ha": 0.64}, OTHER_ORG)
    assert st == 409 and "parcel_id" not in (body or {})


def test_runs_only_start_on_visible_parcels():
    store = memory_storage()
    app = _org_app(store)
    _, a = _asgi(app, "POST", "/v1/parcels", {"external_ref": "a-1", "geometry": VIABLE_PLOT, "area_ha": 0.64}, EXEC_A)
    st, _ = _asgi(app, "POST", "/v1/farm-monitoring/runs", {"parcel_ids": [a["parcel_id"]]}, OTHER_ORG)
    assert st == 404


def test_assign_org_moves_a_logins_parcels_and_is_admin_only():
    store = memory_storage()
    app = _org_app(store)
    _, a = _asgi(app, "POST", "/v1/parcels", {"external_ref": "a-1", "geometry": VIABLE_PLOT, "area_ha": 0.64},
                 {"X-Actor": "solo@x.in", "X-Scope-User": "solo@x.in"})
    assert store.parcels.get(a["parcel_id"]).org_id is None
    assert _asgi(app, "POST", "/v1/parcels/assign-org", {"registered_by": "solo@x.in", "org_id": "org_bank"}, HEAD)[0] == 403
    st, out = _asgi(app, "POST", "/v1/parcels/assign-org", {"registered_by": "solo@x.in", "org_id": "org_bank"})
    assert st == 200 and out["moved"] == 1
    assert store.parcels.get(a["parcel_id"]).org_id == "org_bank"
