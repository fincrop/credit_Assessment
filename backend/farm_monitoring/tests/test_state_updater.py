"""WP7 Parcel State Updater with a fake engine: state per as-of date, per-parcel GeoTIFFs, skips, endpoints."""
from __future__ import annotations

import json
from datetime import date

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from fi_platform.blobs import LocalBlobStore
from fi_platform.storage import Parcel, memory_storage

from farm_monitoring import api as fm_api
from farm_monitoring.state_updater import clip_to_parcel, season_for, season_year, update_parcels

LON0, LAT0 = 75.6440, 19.2680
PARCEL = {"type": "Polygon", "coordinates": [[[LON0, LAT0 - 0.0008], [LON0 + 0.0008, LAT0 - 0.0008],
                                              [LON0 + 0.0008, LAT0], [LON0, LAT0], [LON0, LAT0 - 0.0008]]]}


def _write_cog(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.full((1, 40, 40), value, dtype="float32")
    with rasterio.open(path, "w", driver="GTiff", height=40, width=40, count=1, dtype="float32", crs="EPSG:4326",
                       transform=from_origin(LON0 - 0.001, LAT0 + 0.001, 0.0001, 0.0001), nodata=-9999) as dst:
        dst.write(arr)
        dst.update_tags(product="ndvi")


def _fake_engine(calls):
    def run(req, progress):
        calls.append(req)
        days = ["2026-07-30", "2026-08-14"] if req.as_of < date(2026, 9, 1) else ["2026-07-30", "2026-08-14",
                                                                                   "2026-09-28"]
        products = []
        for d in days:
            _write_cog(req.out_dir / "cog" / f"ndvi_{d}.tif", 0.5)
            products.append({"product": "ndvi", "date": d, "sensor": "S2", "clear_fraction": 0.9,
                             "cog": f"cog/ndvi_{d}.tif"})
        stage = "vegetative" if req.as_of < date(2026, 9, 1) else "boll_development"
        window = {"rule_id": "cotton_pink_bollworm_humid", "kind": "pest_risk_window", "agent": "Pink bollworm",
                  "start": "2026-08-01", "end": "2026-08-06", "days": 6, "severity": "moderate", "active": True,
                  "expires": "2026-08-11", "stage": "squaring", "evidence": {"mean_rh_pct": 86.0},
                  "status": "template", "source": "generic", "note": "a risk window, not a detection"}
        return {"models": {"engine": "raster_v1"}, "knowledge": {"zone": "national"},
                "village_condition": {"status": "near_normal", "years": [2019, 2020, 2021]},
                "onset": {"date": "2026-06-12"},
                "risk": {"fields_with_active": 1, "active_by_agent": {"Pink bollworm": 1},
                         "by_field": {f["field_id"]: [window] for f in req.fields}},
                "rasters": {"products": products},
                "records": [{"field_id": f["field_id"], "crop": f["crop"], "status": "confirmed", "stage": stage,
                             "low_resolution": False,
                             "sowing": {"date": "2026-06-20", "p10": "2026-06-14", "p90": "2026-06-27"},
                             "harvest": {"window": {"start": "2026-10-20", "end": "2026-12-15"}},
                             "stress": {"status": "scored", "latest_class": "healthy"}} for f in req.fields]}
    return run


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("CROP_CACHE_ROOT", str(tmp_path / "cache"))
    store = memory_storage()
    blobs = LocalBlobStore(tmp_path / "bucket")
    farm = store.parcels.put(Parcel(geometry=PARCEL, tenant="t1", external_ref="bhojgaon:750", declared_crop="Cotton",
                                    declared_sowing=date(2026, 6, 20), area_ha=0.9, pixel_class="field_scalar",
                                    lgd={"state": "Maharashtra", "district": "Jalna", "village": "Bhojgaon"}))
    pending = store.parcels.put(Parcel(geometry=PARCEL, tenant="t1", external_ref="x:1", status="pending_boundary",
                                       boundary_confirmed=False, source="delineation_suggested"))
    return store, blobs, farm, pending, tmp_path


def test_two_timestamps_give_two_states_and_a_growing_archive(world):
    store, blobs, farm, pending, tmp = world
    calls = []
    first = update_parcels(store, [farm, pending], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                           engine_run=_fake_engine(calls))
    second = update_parcels(store, [farm], as_of=date(2026, 10, 1), blobs=blobs, out_root=tmp / "runs",
                            engine_run=_fake_engine(calls))

    req = calls[0]
    assert [f["field_id"] for f in req.fields] == [farm.parcel_id]                 # pending parcel not monitored
    assert req.sowing_records == {farm.parcel_id: date(2026, 6, 20)} and req.location["district"] == "Jalna"
    assert {o.parcel_id: o.skipped for o in first.parcels}[pending.parcel_id] == "status pending_boundary"

    history = store.states.history(farm.parcel_id)
    assert [s.as_of.isoformat() for s in history] == ["2026-08-15", "2026-10-01"]
    assert [s.stage for s in history] == ["vegetative", "boll_development"]
    latest = history[-1]
    assert latest.crop_observed == "Cotton" and latest.sowing_p50 == date(2026, 6, 20)
    assert latest.harvest_start == date(2026, 10, 20) and latest.stress_class == "healthy"
    assert latest.health_percentile is None and latest.versions["engine"] == "raster_v1" and latest.picks == []

    rasters = store.rasters.for_parcel(farm.parcel_id, "ndvi")
    assert [r.observed_on.isoformat() for r in rasters] == ["2026-07-30", "2026-08-14", "2026-09-28"]   # deduped
    assert second.parcels[0].rasters == 3 and rasters[-1].stage == "boll_development"
    tif = blobs.get(rasters[0].blob_key)
    assert tif[:2] in (b"II", b"MM") and rasters[0].blob_key.startswith(f"t1/{farm.parcel_id}/2026/kharif/")


def test_clip_is_the_parcel_only(world, tmp_path):
    cog = tmp_path / "c.tif"
    _write_cog(cog, 0.7)
    data = clip_to_parcel(cog, PARCEL)
    from rasterio.io import MemoryFile

    with MemoryFile(data) as mem, mem.open() as src:
        assert src.width < 40 and src.height < 40 and src.crs.to_string() == "EPSG:4326"
        assert np.nanmax(src.read(1)) == pytest.approx(0.7)
    far = {"type": "Polygon", "coordinates": [[[80, 10], [80.001, 10], [80.001, 10.001], [80, 10.001], [80, 10]]]}
    assert clip_to_parcel(cog, far) is None


def test_engine_failure_is_reported_not_raised(world):
    store, blobs, farm, _, tmp = world

    def broken(req, progress):
        raise RuntimeError("Earth Engine quota")

    report = update_parcels(store, [farm], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "r",
                            engine_run=broken)
    assert "Earth Engine quota" in report.parcels[0].skipped and store.states.latest(farm.parcel_id) is None


def test_state_and_timeseries_endpoints(world):
    store, blobs, farm, _, tmp = world
    with pytest.raises(Exception) as err:
        fm_api.parcel_state(farm.parcel_id, None, None, x_tenant="t1", store=store)
    assert getattr(err.value, "status_code", None) == 404
    update_parcels(store, [farm], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_fake_engine([]))
    assert fm_api.parcel_state(farm.parcel_id, None, None, x_tenant="t1", store=store)["stage"] == "vegetative"
    ts = fm_api.parcel_timeseries(farm.parcel_id, "kharif", 2026, x_tenant="t1", store=store)
    assert ts["count"] == 1 and json.dumps(ts)


def test_season_rules():
    assert season_for(date(2026, 8, 15)) == "kharif" and season_for(date(2027, 1, 10)) == "rabi"
    assert season_year(date(2027, 1, 10), "rabi") == 2026 and season_year(date(2026, 11, 1), "rabi") == 2026


def test_baseline_and_risk_window_alerts(world):
    store, blobs, farm, _, tmp = world
    for as_of in (date(2026, 8, 15), date(2026, 10, 1)):
        rep = update_parcels(store, [farm], as_of=as_of, blobs=blobs, out_root=tmp / "runs",
                             engine_run=_fake_engine([]))
    assert rep.parcels[0].alerts_new == 0                                  # same window again: not duplicated
    alerts = store.alerts.for_parcel(farm.parcel_id)
    assert len(alerts) == 1 and alerts[0].type == "pest_risk_window" and alerts[0].agent == "Pink bollworm"
    assert "not a detection" in alerts[0].note

    key = "maharashtra|jalna|bhojgaon"
    base = store.baselines.latest(key)
    assert base.as_of == date(2026, 10, 1) and base.parcel_count == 1 and base.onset["date"] == "2026-06-12"
    assert base.village_condition["status"] == "near_normal"
    assert base.cohort["Cotton"]["n"] == 1 and base.cohort["Cotton"]["sowing"]["p50"] == "2026-06-20"
    assert "by_field" not in base.risk_summary
    assert store.baselines.latest(key, on_or_before=date(2026, 9, 1)).as_of == date(2026, 8, 15)

    out = fm_api.village_baseline_by_name(state="Maharashtra", district="Jalna", village="Bhojgaon", village_code=None,
                                          season=None, year=None, as_of=None, store=store)
    assert out["village_key"] == key
    assert fm_api.parcel_alerts(farm.parcel_id, None, x_tenant="t1", store=store)["count"] == 1
    with pytest.raises(Exception) as err:
        fm_api.village_baseline("nowhere", None, None, None, store)
    assert getattr(err.value, "status_code", None) == 404


def test_forecast_weather_alerts():
    from farm_monitoring.state_updater import weather_alerts_from_forecast

    days = [{"date": f"2026-08-{d:02d}", "rain_mm": 0.0, "tmax": 33.0} for d in range(1, 15)]
    days[0]["rain_mm"] = 120.0                                    # very heavy rain day 1
    days[3]["tmax"] = 41.0                                        # heat day 4
    alerts = weather_alerts_from_forecast("pcl_1", {"days": days}, "kharif", "flowering")
    kinds = {a.type: a for a in alerts}
    assert kinds["heavy_rain"].severity == "high" and kinds["heat"].severity == "moderate"
    assert kinds["dry_spell"].evidence["days"] == 13 and kinds["dry_spell"].severity == "moderate"
    assert all(a.evidence["forecast"] and "not an observation" in a.note for a in alerts)
    assert not [a for a in weather_alerts_from_forecast("pcl_1", {"days": days}, "rabi", "flowering")
                if a.type == "dry_spell"]
    assert weather_alerts_from_forecast("pcl_1", {"days": days}, "kharif", "harvested") == []


def test_forecast_requested_only_for_runs_about_today(world):
    store, blobs, farm, _, tmp = world
    calls = []
    update_parcels(store, [farm], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "a", engine_run=_fake_engine(calls))
    update_parcels(store, [farm], as_of=date.today(), season="kharif", blobs=blobs, out_root=tmp / "b",
                   engine_run=_fake_engine(calls))
    assert calls[0].forecast_days == 0 and calls[1].forecast_days == 16


def test_no_dry_spell_alarm_outside_the_monsoon_or_late_in_the_crop():
    from farm_monitoring.state_updater import weather_alerts_from_forecast

    nov = [{"date": f"2026-11-{d:02d}", "rain_mm": 0.0, "tmax": 31.0} for d in range(1, 15)]
    assert weather_alerts_from_forecast("p", {"days": nov}, "kharif", "flowering") == []
    aug = [{"date": f"2026-08-{d:02d}", "rain_mm": 0.0, "tmax": 31.0} for d in range(1, 15)]
    assert weather_alerts_from_forecast("p", {"days": aug}, "kharif", "maturity") == []
    assert [a.type for a in weather_alerts_from_forecast("p", {"days": aug}, "kharif", "vegetative")] == ["dry_spell"]


def test_a_shifted_window_updates_the_stored_alert(world):
    from fi_platform.storage import Alert

    from farm_monitoring.state_updater import store_alerts

    store, _, farm, _, _ = world
    first = Alert(parcel_id=farm.parcel_id, type="pest_risk_window", severity="moderate", starts=date(2026, 8, 29),
                  expires=date(2026, 10, 6), rule_id="CTN-PINK-BOLLWORM", agent="pink bollworm")
    assert store_alerts(store, farm.parcel_id, [first]) == 1
    shifted = Alert(parcel_id=farm.parcel_id, type="pest_risk_window", severity="moderate", starts=date(2026, 8, 19),
                    expires=date(2026, 11, 17), rule_id="CTN-PINK-BOLLWORM", agent="pink bollworm")
    other = Alert(parcel_id=farm.parcel_id, type="pest_risk_window", severity="moderate", starts=date(2026, 7, 10),
                  expires=date(2026, 7, 22), rule_id="CTN-WHITEFLY", agent="whitefly")
    assert store_alerts(store, farm.parcel_id, [shifted, other]) == 1          # only the whitefly is new
    pbw = [a for a in store.alerts.for_parcel(farm.parcel_id) if a.rule_id == "CTN-PINK-BOLLWORM"]
    assert len(pbw) == 1 and pbw[0].alert_id == first.alert_id
    assert (pbw[0].starts, pbw[0].expires) == (date(2026, 8, 19), date(2026, 11, 17))


def test_two_spells_in_one_run_stay_two_alerts(world):
    from fi_platform.storage import Alert

    from farm_monitoring.state_updater import store_alerts

    store, _, farm, _, _ = world
    a = Alert(parcel_id=farm.parcel_id, type="pest_risk_window", severity="moderate", starts=date(2026, 8, 1),
              expires=date(2026, 8, 16), rule_id="CTN-JASSID")
    b = Alert(parcel_id=farm.parcel_id, type="pest_risk_window", severity="high", starts=date(2026, 8, 16),
              expires=date(2026, 9, 14), rule_id="CTN-JASSID")
    assert store_alerts(store, farm.parcel_id, [a, b]) == 2
    assert store_alerts(store, farm.parcel_id, [a, b]) == 0                    # rerun: same two, no duplicates
    assert len(store.alerts.for_parcel(farm.parcel_id)) == 2
