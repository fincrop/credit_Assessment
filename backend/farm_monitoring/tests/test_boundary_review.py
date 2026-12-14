"""S18 review flow: checks are stored per run, enter the queue only when two runs agree, and a
boundary changes only when a person accepts (decision 4.4)."""
from __future__ import annotations

from datetime import date

import pytest

from fi_platform.storage import Lgd, Parcel, memory_storage
from farm_monitoring import api as fm_api
from farm_monitoring.state_updater import store_boundary_check

GEOM = {"type": "Polygon", "coordinates": [[[70.800, 22.300], [70.8012, 22.300], [70.8012, 22.3012],
                                            [70.800, 22.3012], [70.800, 22.300]]]}
SHIFTED = {"type": "Polygon", "coordinates": [[[70.800, 22.2998], [70.8012, 22.2998], [70.8012, 22.3010],
                                               [70.800, 22.3010], [70.800, 22.2998]]]}


def _parcel(store, **kw):
    return store.parcels.put(Parcel(parcel_id="pcl_b", tenant="t1", geometry=GEOM, area_ha=1.4,
                                    lgd=Lgd(state="Gujarat", district="Rajkot", village="Khambha"),
                                    declared_crop="Groundnut", pixel_class="field_map", **kw))


def _result(status="displaced", **kw):
    return {"status": status, "reason": "x", "shares": {"main": 0.83, "non_crop": 0.17}, "effective_pixels": 120,
            "inside_pixels": 144, "shift_m": [20.0, 0.0], "suggested_geometry": SHIFTED,
            "method_version": "boundary_v1", **kw}


def test_review_stage_needs_two_agreeing_runs_and_respects_a_rejection():
    store = memory_storage()
    p = _parcel(store)
    first = store_boundary_check(store, p, _result(), run_id="r1", as_of=date(2027, 8, 1), season="kharif", year=2027)
    assert first.review_stage == "provisional"
    second = store_boundary_check(store, p, _result(), run_id="r2", as_of=date(2027, 8, 6), season="kharif", year=2027)
    assert second.review_stage == "suggested"
    assert [c.check_id for c in store.boundary_checks.review_queue("t1")] == [second.check_id]
    ok = store_boundary_check(store, p, _result("consistent", suggested_geometry=None), run_id="r3",
                              as_of=date(2027, 8, 11), season="kharif", year=2027)
    assert ok.review_stage == "none"
    store.boundary_checks.decide(second.check_id, "rejected", "agronomist@x", "line is right")
    again = store_boundary_check(store, p, _result(), run_id="r4", as_of=date(2027, 8, 16), season="kharif", year=2027)
    assert again.review_stage == "none"                      # a person confirmed this line for this finding
    assert store_boundary_check(store, p, None, run_id="r5", as_of=date(2027, 8, 21), season="kharif", year=2027) is None


def test_accept_creates_a_new_version_and_reject_changes_nothing():
    store = memory_storage()
    p = _parcel(store)
    store_boundary_check(store, p, _result(), run_id="r1", as_of=date(2027, 8, 1), season="kharif", year=2027)
    c = store_boundary_check(store, p, _result(), run_id="r2", as_of=date(2027, 8, 6), season="kharif", year=2027)
    out = fm_api.decide_parcel_boundary("pcl_b", c.check_id, "accept", fm_api.BoundaryDecisionIn(note="GPS offset"),
                                        x_tenant="t1", store=store)
    assert out["decision"] == "accepted" and out["boundary_version"] == 2
    parcel = store.parcels.get("pcl_b")
    assert parcel.boundary_version == 2 and parcel.geometry["coordinates"][0][0][1] == pytest.approx(22.2998)
    assert parcel.verdicts["boundary"]["from_check"] == c.check_id
    versions = fm_api.parcel_boundary_versions("pcl_b", x_tenant="t1", store=store)["versions"]
    assert [(v["version"], v["source"]) for v in versions] == [(1, "registered"), (2, "accepted_suggestion")]
    assert versions[0]["geometry"]["coordinates"][0][0][1] == pytest.approx(22.300)    # the old line is kept
    with pytest.raises(Exception):                                                     # decided once
        fm_api.decide_parcel_boundary("pcl_b", c.check_id, "reject", fm_api.BoundaryDecisionIn(), x_tenant="t1",
                                      store=store)
    assert store.boundary_checks.review_queue("t1") == []

    nxt = store_boundary_check(store, store.parcels.get("pcl_b"), _result("foreign_area", suggested_geometry=GEOM),
                               run_id="r3", as_of=date(2027, 8, 11), season="kharif", year=2027)
    assert nxt.boundary_version == 2 and nxt.review_stage == "provisional"           # new version: fresh start
    fm_api.decide_parcel_boundary("pcl_b", nxt.check_id, "ask-farmer", fm_api.BoundaryDecisionIn(note="photo"),
                                  x_tenant="t1", store=store)
    assert store.parcels.get("pcl_b").boundary_version == 2 and store.boundary_checks.get(nxt.check_id).decision == "asked_farmer"


def test_accept_without_a_suggestion_needs_a_drawn_line():
    store = memory_storage()
    p = _parcel(store)
    c = store_boundary_check(store, p, _result("mixed_sowing", suggested_geometry=None), run_id="r1",
                             as_of=date(2027, 8, 1), season="kharif", year=2027)
    with pytest.raises(Exception):
        fm_api.decide_parcel_boundary("pcl_b", c.check_id, "accept", fm_api.BoundaryDecisionIn(), x_tenant="t1",
                                      store=store)
    out = fm_api.decide_parcel_boundary("pcl_b", c.check_id, "accept", fm_api.BoundaryDecisionIn(geometry=SHIFTED),
                                        x_tenant="t1", store=store)
    assert out["boundary_version"] == 2
    assert fm_api.parcel_boundary_versions("pcl_b", x_tenant="t1", store=store)["versions"][-1]["source"] == "redrawn"


def test_endpoints_and_queue_respect_tenants():
    store = memory_storage()
    p = _parcel(store)
    store_boundary_check(store, p, _result(), run_id="r1", as_of=date(2027, 8, 1), season="kharif", year=2027)
    store_boundary_check(store, p, _result(), run_id="r2", as_of=date(2027, 8, 6), season="kharif", year=2027)
    got = fm_api.parcel_boundary_check("pcl_b", x_tenant="t1", store=store)
    assert got["latest"]["review_stage"] == "suggested" and len(got["history"]) == 1
    assert fm_api.boundary_reviews(limit=50, x_tenant="t1", store=store)["count"] == 1
    assert fm_api.boundary_reviews(limit=50, x_tenant="t2", store=store)["count"] == 0
    with pytest.raises(Exception):
        fm_api.parcel_boundary_check("pcl_b", x_tenant="t2", store=store)


def test_esg_plot_rows_carry_the_boundary_status():
    from esg_carbon.service import _boundary_status

    store = memory_storage()
    p = _parcel(store)
    assert _boundary_status(store, p) is None
    store_boundary_check(store, p, _result(), run_id="r1", as_of=date(2027, 8, 1), season="kharif", year=2027)
    assert _boundary_status(store, p)["status"] == "displaced"
