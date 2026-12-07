"""Farm dashboard data: sowing-to-harvest window, per-look details, weather, raster stats and previews."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from fi_platform.blobs import LocalBlobStore
from fi_platform.storage import Parcel, memory_storage

from farm_monitoring import api as fm_api
from farm_monitoring.preview import render_preview
from farm_monitoring.registry.service import RegistrationError, RegistrationRequest, register_parcel
from farm_monitoring.state_updater import (HARVEST_GRACE_DAYS, PRE_SOWING_DAYS, clip_to_parcel, monitoring_window,
                                           raster_stats, update_parcels)
from farm_monitoring.tests.test_state_updater import PARCEL, _fake_engine, _write_cog

LOOKS = [
    {"date": "2026-07-20", "das": 30, "class": "healthy", "type": None, "z": {"ndvi": 0.1, "ndre": 0.0, "ndmi": 0.2},
     "stressed_fraction": 0.0, "confirmed": False, "reference": "crop_curve"},
    {"date": "2026-08-04", "das": 45, "class": "mild", "type": "Nutrient deficiency",
     "z": {"ndvi": -1.1, "ndre": -1.6, "ndmi": -0.3}, "stressed_fraction": 0.4, "confirmed": False,
     "reference": "crop_curve"},
]
WEATHER = {"source": "CHIRPS / ERA5-Land", "days": [
    {"date": "2026-08-01", "rain_mm": 12.0, "tmax": 31.0, "tmin": 23.0, "et0": 4.1, "vpd": 1.0, "soil_water": 0.6},
    {"date": "2026-08-02", "rain_mm": 0.0, "tmax": 33.0, "tmin": 24.0, "et0": 4.6, "vpd": 1.3, "soil_water": 0.55}]}


def _detail_engine(calls):
    base = _fake_engine(calls)

    def run(req, progress):
        doc = base(req, progress)
        for r in doc["records"]:
            r["looks"] = LOOKS
            r["das"] = 56
            r["last_clear_observation"] = "2026-08-14"
            r["yield"] = {"basis": "peers", "yield_index": 0.94, "label": "near peers"}
        doc["weather"] = WEATHER
        return doc
    return run


@pytest.fixture
def farm_world(tmp_path, monkeypatch):
    monkeypatch.setenv("CROP_CACHE_ROOT", str(tmp_path / "cache"))
    store = memory_storage()
    blobs = LocalBlobStore(tmp_path / "bucket")
    farm = store.parcels.put(Parcel(
        geometry=PARCEL, tenant="t1", external_ref="Ramesh north plot", declared_crop="Cotton",
        declared_sowing=date(2026, 6, 20), declared_harvest=date(2026, 12, 10), sowing_type="direct_sowing",
        area_ha=0.9, pixel_class="field_scalar",
        lgd={"state": "Maharashtra", "district": "Jalna", "village": "Bhojgaon"}))
    return store, blobs, farm, tmp_path


def test_window_runs_from_sowing_to_harvest():
    p = Parcel(geometry=PARCEL, declared_sowing=date(2025, 10, 15), declared_harvest=date(2026, 3, 30))
    assert monitoring_window(p, date(2026, 11, 27)) == (date(2026, 3, 30) + timedelta(days=HARVEST_GRACE_DAYS), None)
    assert monitoring_window(p, date(2026, 1, 10)) == (date(2026, 1, 10), None)
    as_of, why = monitoring_window(p, date(2025, 9, 1))
    assert as_of is None and "not sown yet" in why


def test_window_without_harvest_date_ends_with_the_crop_cycle():
    # Groundnut (national pack: longest season 130 days) sown on 4 Jul: a run in
    # December answers for that cycle, not for whatever was sown after it.
    gnut = Parcel(geometry=PARCEL, declared_crop="Groundnut", declared_sowing=date(2026, 7, 4),
                  lgd={"state": "Gujarat"})
    end = date(2026, 7, 4) + timedelta(days=130 + HARVEST_GRACE_DAYS)
    assert monitoring_window(gnut, date(2026, 12, 1)) == (end, None)
    assert monitoring_window(gnut, date(2026, 9, 1)) == (date(2026, 9, 1), None)   # still in season
    # Cotton is picked until the last pick, not the end of the NDVI season.
    cotton = Parcel(geometry=PARCEL, declared_crop="Cotton", declared_sowing=date(2026, 6, 1),
                    lgd={"state": "Karnataka"})              # national rule (no state pack)
    assert monitoring_window(cotton, date(2027, 6, 1))[0] == date(2026, 6, 1) + timedelta(days=230 + HARVEST_GRACE_DAYS)
    # Unknown crop or perennial: no cycle length, so the run goes to the as-of date.
    odd = Parcel(geometry=PARCEL, declared_crop="Dragonfruit", declared_sowing=date(2026, 1, 1))
    assert monitoring_window(odd, date(2026, 12, 1)) == (date(2026, 12, 1), None)


def test_neighbours_ending_close_together_share_one_run(farm_world):
    store, blobs, farm, tmp = farm_world
    near = store.parcels.put(farm.model_copy(update={
        "parcel_id": "pcl_near", "external_ref": "near", "declared_harvest": date(2026, 12, 16)}))
    far = store.parcels.put(farm.model_copy(update={
        "parcel_id": "pcl_far", "external_ref": "far", "declared_harvest": date(2026, 11, 1)}))
    calls = []
    update_parcels(store, [farm, near, far], as_of=date(2027, 2, 1), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine(calls))
    runs = sorted((c.as_of, sorted(f["field_id"] for f in c.fields)) for c in calls)
    grace = timedelta(days=HARVEST_GRACE_DAYS)
    assert runs == [(date(2026, 11, 1) + grace, ["pcl_far"]),
                    (date(2026, 12, 16) + grace, sorted([farm.parcel_id, "pcl_near"]))]


def test_engine_gets_the_crop_window_and_detail(farm_world):
    store, blobs, farm, tmp = farm_world
    calls = []
    update_parcels(store, [farm], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine(calls))
    req = calls[0]
    assert req.window_start == date(2026, 6, 20) - timedelta(days=PRE_SOWING_DAYS)
    assert req.detail is True and req.season == "kharif" and req.year == 2026
    assert req.lineage["sowing_types"] == {farm.parcel_id: "direct_sowing"}


def test_rabi_sowing_is_monitored_in_its_own_season_after_harvest(farm_world):
    store, blobs, _, tmp = farm_world
    chilli = store.parcels.put(Parcel(geometry=PARCEL, tenant="t1", declared_crop="Chilli",
                                      declared_sowing=date(2025, 11, 20), declared_harvest=date(2026, 4, 15),
                                      lgd={"state": "Andhra Pradesh", "village": "Upputur"}))
    calls = []
    update_parcels(store, [chilli], as_of=date(2026, 11, 27), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine(calls))
    req = calls[0]
    assert req.as_of == date(2026, 4, 15) + timedelta(days=HARVEST_GRACE_DAYS)
    assert (req.season, req.year) == ("rabi", 2025) and req.forecast_days == 0


def test_crop_known_only_in_rabi_runs_in_rabi_even_when_sown_in_august(farm_world):
    store, blobs, _, tmp = farm_world
    potato = store.parcels.put(Parcel(geometry=PARCEL, tenant="t1", declared_crop="Potato",
                                      declared_sowing=date(2026, 8, 6), declared_harvest=date(2026, 11, 25),
                                      lgd={"state": "Maharashtra", "district": "Pune", "village": "Pune"}))
    calls = []
    update_parcels(store, [potato], as_of=date(2026, 12, 1), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine(calls))
    assert (calls[0].season, calls[0].year) == ("rabi", 2026)


def test_village_context_state_carries_no_parcel_health(farm_world):
    store, blobs, farm, tmp = farm_world
    tiny = store.parcels.put(farm.model_copy(update={"parcel_id": "pcl_tiny", "external_ref": "tiny",
                                                    "pixel_class": "village_context"}))
    update_parcels(store, [tiny], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine([]))
    st = store.states.latest("pcl_tiny")
    assert st.stress_class is None and st.health_percentile is None
    assert st.looks and all(lk["class"] == "village_context" and "z" not in lk for lk in st.looks)
    assert st.yield_estimate["basis"] == "village_context" and "yield_index" not in st.yield_estimate


def test_transplanted_rice_clock_starts_at_the_nursery_sowing(farm_world):
    store, blobs, _, tmp = farm_world
    rice = store.parcels.put(Parcel(geometry=PARCEL, tenant="t1", declared_crop="Rice", sowing_type="transplanting",
                                    declared_sowing=date(2026, 6, 20), lgd={"state": "Punjab", "village": "Fatehgarh"}))
    calls = []
    update_parcels(store, [rice], as_of=date(2026, 9, 1), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine(calls))
    nursery = date(2026, 6, 20) - timedelta(days=21)             # Rice pack: transplant_age_days 21
    assert calls[0].sowing_records == {rice.parcel_id: nursery}
    assert calls[0].window_start == nursery - timedelta(days=PRE_SOWING_DAYS)
    sm = store.states.latest(rice.parcel_id).sowing_model
    assert sm["transplanted_on"] == "2026-06-20" and sm["nursery_days"] == 21


def test_no_crop_cycle_is_said_plainly_and_harvest_seen_is_kept(farm_world):
    store, blobs, farm, tmp = farm_world
    bare = store.parcels.put(farm.model_copy(update={"parcel_id": "pcl_bare", "external_ref": "bare"}))
    base = _detail_engine([])

    def engine(req, progress):
        doc = base(req, progress)
        for r in doc["records"]:
            if r["field_id"] == "pcl_bare":
                r.update(phenology_status="no_cycle", das=90, stage="maturity", status="provisional")
            else:
                r.update(phenology_status="ok", harvest={"observed": True, "date": "2026-10-08",
                                                         "window": {"start": "2026-10-10", "end": "2026-11-03"}})
        return doc

    update_parcels(store, [farm, bare], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                   engine_run=engine)
    st = store.states.latest("pcl_bare")
    assert st.stage == "no_crop_seen" and st.harvest_start is None and st.harvest_observed is None
    assert st.yield_estimate["basis"] == "no_crop_seen" and st.crop_observed is None
    seen = store.states.latest(farm.parcel_id)
    assert seen.harvest_observed == date(2026, 10, 8) and seen.harvest_start == date(2026, 10, 10)


def test_state_keeps_looks_weather_and_yield(farm_world):
    store, blobs, farm, tmp = farm_world
    update_parcels(store, [farm], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine([]))
    st = fm_api.parcel_state(farm.parcel_id, None, None, x_tenant="t1", store=store)
    assert st["das"] == 56 and st["last_clear_observation"] == "2026-08-14"
    assert [lk["type"] for lk in st["looks"]] == [None, "Nutrient deficiency"]
    assert st["weather"]["totals"] == {"rain_mm": 12.0, "rainy_days": 1, "tmax_mean": 32.0, "tmin_mean": 23.5,
                                       "hottest": 33.0}
    assert st["yield_estimate"]["yield_index"] == 0.94


def test_archived_rasters_carry_mean_and_bounds(farm_world):
    store, blobs, farm, tmp = farm_world
    update_parcels(store, [farm], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine([]))
    r = store.rasters.for_parcel(farm.parcel_id, "ndvi")[0]
    assert r.meta["stats"]["mean"] == pytest.approx(0.5) and r.meta["stats"]["valid_pixels"] > 0
    (s, w), (n, e) = r.bounds
    assert s < n and w < e


def test_raster_stats_of_a_class_product(tmp_path):
    cog = tmp_path / "s.tif"
    _write_cog(cog, 3.0)
    stats = raster_stats(clip_to_parcel(cog, PARCEL), "stress_class")
    assert stats["class_share"] == {"3": 1.0} and "mean" not in stats


def test_preview_is_transparent_outside_the_farm(tmp_path):
    from io import BytesIO

    from PIL import Image

    cog = tmp_path / "n.tif"
    _write_cog(cog, 0.8)
    big = {"type": "Polygon", "coordinates": [[[PARCEL["coordinates"][0][0][0] - 0.0005,
                                                 PARCEL["coordinates"][0][0][1] - 0.0005],
                                                [PARCEL["coordinates"][0][0][0] + 0.0003,
                                                 PARCEL["coordinates"][0][0][1] + 0.0010],
                                                [PARCEL["coordinates"][0][0][0] + 0.0012,
                                                 PARCEL["coordinates"][0][0][1] - 0.0005],
                                                [PARCEL["coordinates"][0][0][0] - 0.0005,
                                                 PARCEL["coordinates"][0][0][1] - 0.0005]]]}   # a triangle
    png, bounds = render_preview(clip_to_parcel(cog, big), "ndvi", geometry=big)
    img = np.asarray(Image.open(BytesIO(png)))
    alpha = img[..., 3]
    assert alpha.max() == 255 and alpha.min() == 0          # farm drawn, the triangle's outside transparent
    assert max(img.shape[:2]) >= 200                         # resampled smooth, not 10 m blocks
    inside = img[alpha == 255][:, :3]
    assert (inside == (0x1E, 0x7A, 0x34)).all(axis=1).mean() > 0.9   # NDVI 0.8 -> template "Peak" green
    assert bounds[0][0] < bounds[1][0]


def test_value_grid_and_template_classes(tmp_path):
    from farm_monitoring import palettes
    from farm_monitoring.preview import value_grid

    cog = tmp_path / "v.tif"
    _write_cog(cog, 0.52)
    grid = value_grid(clip_to_parcel(cog, PARCEL), "ndvi", PARCEL)
    vals = [v for v in grid["values"] if v is not None]
    assert vals and abs(vals[0] - 0.52) < 1e-3 and None in grid["values"]   # outside the farm is null
    assert palettes.classify("ndvi", 0.60)["label"] == "Good"                 # an edge takes the higher class
    assert palettes.classify("ndvi", 0.1)["label"] == "Bare / harvested"
    assert palettes.classify("anomaly", -1.2)["label"] == "Mild"          # engine: mild is -1.5 <= z < -1
    assert palettes.classify("anomaly", -1.7)["label"] == "Moderate"
    stress = palettes.legend("stress_class")["classes"]
    assert stress[0]["label"] == "No stress"
    assert all(c["color"] != palettes.NO_DATA for c in stress)            # a young crop never looks like cloud


def test_stress_map_draws_the_edge_ring_with_the_field_class_and_keeps_cloud_missing(tmp_path):
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.warp import transform as warp_xy

    from farm_monitoring.preview import value_grid
    from farm_monitoring.tests.test_state_updater import LAT0, LON0

    # The farm covers columns/rows 10..17 of a 0.0001 deg grid. Ring = -1 (edge, not scored),
    # inside = 1 (no stress), a 2x2 cloud (NaN) in the middle.
    arr = np.full((40, 40), np.nan, np.float32)
    arr[10:18, 10:18] = -1
    arr[11:17, 11:17] = 1
    arr[13:15, 13:15] = np.nan
    cog = tmp_path / "s.tif"
    with rasterio.open(cog, "w", driver="GTiff", height=40, width=40, count=1, dtype="float32", crs="EPSG:4326",
                       transform=from_origin(LON0 - 0.001, LAT0 + 0.001, 0.0001, 0.0001), nodata=np.nan) as dst:
        dst.write(arr[None])
    grid = value_grid(cog.read_bytes(), "stress_class", PARCEL)
    left, bottom, right, top = grid["bounds_3857"]
    w, h, vals = grid["width"], grid["height"], grid["values"]

    def at(lon, lat):
        (x,), (y,) = warp_xy("EPSG:4326", "EPSG:3857", [lon], [lat])
        c = int((x - left) / (right - left) * w)
        r = int((top - y) / (top - bottom) * h)
        return vals[r * w + c]

    assert at(LON0 + 0.00005, LAT0 - 0.0004) == 1          # edge ring: drawn with the field's class
    assert at(LON0 + 0.0004, LAT0 - 0.0004) is None        # cloud in the middle stays missing (grey)
    assert -1 not in vals


def test_registration_keeps_harvest_and_sowing_type():
    store = memory_storage()
    res = register_parcel(RegistrationRequest(
        tenant="t1", external_ref="My farm", geometry=PARCEL, declared_crop="Cotton",
        declared_sowing=date(2026, 6, 20), declared_harvest=date(2026, 12, 1), sowing_type="transplanting"), store)
    out = res.to_dict()
    assert out["declared_harvest"] == "2026-12-01" and out["sowing_type"] == "transplanting"
    with pytest.raises(RegistrationError):
        register_parcel(RegistrationRequest(tenant="t1", geometry=PARCEL, declared_sowing=date(2026, 6, 20),
                                            declared_harvest=date(2026, 6, 1)), store)


def test_crop_catalog_lists_library_crops_with_local_names():
    out = fm_api.crop_catalog()
    names = {c["name"]: c["aliases"] for c in out["crops"]}
    assert "Cotton" in names and "kapas" in names["Cotton"] and "Others" not in names


def test_run_progress_is_tracked(farm_world, monkeypatch):
    from fastapi import BackgroundTasks

    store, blobs, farm, tmp = farm_world
    import farm_monitoring.state_updater as su

    real = su.update_parcels
    monkeypatch.setattr(su, "update_parcels", lambda store_, parcels, **kw: real(
        store_, parcels, blobs=blobs, out_root=tmp / "runs", engine_run=_detail_engine([]),
        **{k: v for k, v in kw.items() if k not in ("village_normal",)}))
    tasks = BackgroundTasks()
    started = fm_api.start_run(fm_api.RunIn(as_of=date(2026, 8, 15), parcel_ids=[farm.parcel_id]), tasks,
                               x_tenant="t1", store=store)
    assert fm_api.run_status(started["run_id"], x_tenant="t1")["status"] == "queued"
    for t in tasks.tasks:
        t.func(*t.args, **t.kwargs)
    done = fm_api.run_status(started["run_id"], x_tenant="t1")
    assert done["status"] == "done" and done["report"]["parcels"][0]["rasters"] == 2
    assert fm_api.latest_run(farm.parcel_id, x_tenant="t1")["run"]["run_id"] == started["run_id"]
    with pytest.raises(Exception):
        fm_api.run_status(started["run_id"], x_tenant="other")


def test_parcel_season_comes_from_its_sowing_not_the_run_date(farm_world):
    store, blobs, _, tmp = farm_world
    oct_sown = store.parcels.put(Parcel(geometry=PARCEL, tenant="t1", declared_crop="Chilli",
                                        declared_sowing=date(2025, 10, 15), declared_harvest=date(2026, 3, 31)))
    calls = []
    update_parcels(store, [oct_sown], as_of=date(2026, 3, 31), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine(calls))
    assert (calls[0].season, calls[0].year) == ("kharif", 2025)


def test_a_look_without_any_reference_is_not_called_healthy():
    from farm_monitoring.state_updater import _look

    lk = {"date": "2026-03-30", "das": 166, "class": "healthy", "type": None,
          "z": {"ndvi": None, "ndre": None, "ndmi": None}, "reference": "none"}
    assert _look(lk)["class"] == "not_compared"
    assert _look(LOOKS[0])["class"] == "healthy"


def test_weather_events_follow_imd_rules():
    from farm_monitoring.state_updater import weather_events

    days = [{"date": f"2026-07-{d:02d}", "rain_mm": 0.0, "tmax": 33.0} for d in range(1, 16)]
    days += [{"date": "2026-07-16", "rain_mm": 120.0, "tmax": 30.0}, {"date": "2026-07-17", "rain_mm": 70.0, "tmax": 41.0}]
    ev = weather_events(days, "kharif")
    kinds = [(e["type"], e["severity"]) for e in ev]
    assert ("dry_spell", "high") in kinds and ("heavy_rain", "high") in kinds
    assert ("heavy_rain", "moderate") in kinds and ("heat", "moderate") in kinds
    assert not any(e["type"] == "dry_spell" for e in weather_events(days, "rabi"))


def test_dashboard_is_one_call_without_pixels(farm_world):
    store, blobs, farm, tmp = farm_world
    update_parcels(store, [farm], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine([]))
    out = fm_api.parcel_dashboard(farm.parcel_id, x_tenant="t1", store=store)
    assert out["farm"]["external_ref"] == "Ramesh north plot" and out["state"]["das"] == 56
    assert "weather" not in out["state"] and out["weather"]["totals"]["rain_mm"] == 12.0
    assert out["weather"]["events"] == []
    assert [f["observed_on"] for f in out["frames"]] == ["2026-07-30", "2026-08-14"]
    assert "looks" not in out["history"][0] and out["alerts"]


def test_the_page_can_load_in_three_parts_that_match_the_one_call(farm_world):
    store, blobs, farm, tmp = farm_world
    update_parcels(store, [farm], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine([]))
    whole = fm_api.parcel_dashboard(farm.parcel_id, x_tenant="t1", store=store)
    summary = fm_api.parcel_summary(farm.parcel_id, x_tenant="t1", store=store)
    frames = fm_api.parcel_frames(farm.parcel_id, x_tenant="t1", store=store)
    weather = fm_api.parcel_weather(farm.parcel_id, x_tenant="t1", store=store)
    assert summary["state"] == whole["state"] and summary["alerts"] == whole["alerts"]
    assert "frames" not in summary and "weather" not in summary
    assert frames["frames"] == whole["frames"] and frames["legends"] == whole["legends"]
    assert weather["weather"] == whole["weather"]
    # The image index carries only what the date strip needs.
    assert set(frames["frames"][0]) == {"raster_id", "product", "observed_on", "bounds", "stats", "stage", "sensor",
                                        "clear_fraction", "imputed", "quality"}


def test_preview_is_rendered_at_archive_and_served_from_it(farm_world):
    from farm_monitoring.archive import archive_raster

    store, blobs, farm, tmp = farm_world
    cog = tmp / "a.tif"
    _write_cog(cog, 0.6)
    r = archive_raster(store, blobs, farm, "ndvi", clip_to_parcel(cog, PARCEL), observed_on=date(2026, 8, 1),
                       season="kharif", year=2026,
                       meta={"legend": {"vmin": 0, "vmax": 0.9, "ramp": ["#000000", "#00ff00"]}})
    assert blobs.get(r.meta["preview_key"])[:4] == b"\x89PNG" and r.meta["preview_bounds"]
    resp = fm_api.preview_parcel_raster(farm.parcel_id, r.raster_id, x_tenant="t1", store=store, blobs=blobs)
    assert resp.media_type == "image/png" and "max-age=86400" in resp.headers["Cache-Control"]


def test_preview_cache_never_crosses_tenants(farm_world):
    from farm_monitoring.archive import archive_raster

    store, blobs, farm, tmp = farm_world
    cog = tmp / "b.tif"
    _write_cog(cog, 0.6)
    r = archive_raster(store, blobs, farm, "ndvi", clip_to_parcel(cog, PARCEL), observed_on=date(2026, 8, 2),
                       season="kharif", year=2026, meta={"legend": {"vmin": 0, "vmax": 0.9, "ramp": ["#000000", "#ffffff"]}})
    fm_api.preview_parcel_raster(farm.parcel_id, r.raster_id, x_tenant="t1", store=store, blobs=blobs)   # cached
    with pytest.raises(Exception) as err:
        fm_api.preview_parcel_raster(farm.parcel_id, r.raster_id, x_tenant="intruder", store=store, blobs=blobs)
    assert getattr(err.value, "status_code", None) == 404


def test_farm_list_summary_carries_stage_health_and_risk_windows(farm_world):
    store, blobs, farm, tmp = farm_world
    update_parcels(store, [farm], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine([]))
    plain = fm_api.list_parcels(status=None, village=None, limit=200, summary=False, x_tenant="t1", store=store)
    assert "summary" not in plain["parcels"][0]

    out = fm_api.list_parcels(status=None, village=None, limit=200, summary=True, x_tenant="t1", store=store)
    s = out["parcels"][0]["summary"]
    assert s["monitored"] is True and s["as_of"] == "2026-08-15" and s["das"] == 56
    assert s["health"] in ("healthy", "mild", "moderate", "severe") and s["village_context"] is False
    assert s["risk_windows_season"] == sum(1 for a in store.alerts.for_parcel(farm.parcel_id)
                                           if a.type in ("pest_risk_window", "disease_risk_window"))


def test_farm_list_summary_never_scores_village_context_or_unmonitored_farms(farm_world):
    store, blobs, farm, tmp = farm_world
    small = store.parcels.put(Parcel(
        geometry=PARCEL, tenant="t1", external_ref="tiny", declared_crop="Cotton",
        declared_sowing=date(2026, 6, 20), declared_harvest=date(2026, 12, 10), area_ha=0.2,
        pixel_class="village_context", lgd={"state": "Maharashtra", "district": "Jalna", "village": "Bhojgaon"}))
    update_parcels(store, [small], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs",
                   engine_run=_detail_engine([]))
    out = fm_api.list_parcels(status=None, village=None, limit=200, summary=True, x_tenant="t1", store=store)
    by_ref = {p["external_ref"]: p["summary"] for p in out["parcels"]}
    assert by_ref["tiny"]["health"] is None and by_ref["tiny"]["village_context"] is True
    assert by_ref["Ramesh north plot"] == {"monitored": False, "risk_windows_open": 0,
                                           "risk_windows_upcoming": 0, "risk_windows_season": 0}


def test_stage_schedule_walks_the_crop_calendar_from_sowing():
    from datetime import date
    from types import SimpleNamespace

    from farm_monitoring.stage_schedule import stage_schedule

    parcel = SimpleNamespace(parcel_id="p1", declared_crop="chilli", declared_sowing=date(2025, 10, 15),
                             lgd=SimpleNamespace(state="Andhra Pradesh", district="Bapatla", taluka=None))
    state = SimpleNamespace(season="rabi", sowing_model={}, sowing_p50=date(2025, 10, 15),
                            harvest_end=None, as_of=date(2026, 3, 31))
    out = stage_schedule(parcel, state)
    names = [b["stage"] for b in out]
    assert out[0]["start"] == "2025-10-15"
    assert names.index("vegetative") < names.index("reproductive") < names.index("maturity")
    for a, b in zip(out, out[1:]):                   # contiguous, no gaps or overlaps
        assert date.fromisoformat(b["start"]) == date.fromisoformat(a["end"]) + (date(2000, 1, 2) - date(2000, 1, 1))
    assert out[-1]["end"] >= "2026-03-31"


def test_stage_schedule_is_none_without_a_crop_or_state():
    from types import SimpleNamespace

    from farm_monitoring.stage_schedule import safe_stage_schedule

    assert safe_stage_schedule(SimpleNamespace(declared_crop=None), SimpleNamespace()) is None
    assert safe_stage_schedule(SimpleNamespace(declared_crop="Cotton"), None) is None


def test_cycle_end_respects_the_pack_cut_off():
    # Telangana cotton: picking ends 31 Dec, whatever the last-pick day count says.
    late = Parcel(geometry=PARCEL, declared_crop="Cotton", declared_sowing=date(2026, 7, 20),
                  lgd={"state": "Telangana"})
    assert monitoring_window(late, date(2027, 6, 1))[0] == date(2026, 12, 31) + timedelta(days=HARVEST_GRACE_DAYS)


def test_declared_sowing_two_weeks_off_the_canopy_is_corrected(farm_world):
    store, blobs, farm, tmp = farm_world
    base = _detail_engine([])

    def engine(req, progress):
        doc = base(req, progress)
        for r in doc["records"]:
            r["sowing_model"] = {"date": "2026-06-04", "shift_days": -16, "stretch": 1.0, "rmse": 0.04, "used": True}
        return doc

    update_parcels(store, [farm], as_of=date(2026, 8, 15), blobs=blobs, out_root=tmp / "runs", engine_run=engine)
    st = store.states.latest(farm.parcel_id)
    assert st.sowing_p50 == date(2026, 6, 4) and st.das == (date(2026, 8, 15) - date(2026, 6, 4)).days
    chk = st.sowing_model["declared_check"]
    assert chk["status"] == "corrected" and chk["declared"] == "2026-06-20" and chk["days"] == -16


def test_stage_is_harvested_from_the_declared_harvest_on(farm_world):
    from farm_monitoring.stage_schedule import stage_on, stage_schedule

    store, blobs, farm, tmp = farm_world                  # cotton, sown 20 Jun, declared harvest 10 Dec
    base = _detail_engine([])

    def engine(req, progress):
        doc = base(req, progress)
        for r in doc["records"]:
            r["stage"] = "picking"                         # the clock alone would still say picking
        return doc

    update_parcels(store, [farm], as_of=date(2027, 1, 20), blobs=blobs, out_root=tmp / "runs", engine_run=engine)
    st = store.states.latest(farm.parcel_id)
    assert st.stage == "harvested"
    sched = stage_schedule(farm, st)
    assert stage_on(sched, date(2026, 12, 10)) == "harvested" and stage_on(sched, date(2026, 12, 9)) != "harvested"
    assert stage_on(sched, date(2026, 12, 20)) == "harvested"    # later greening is not this crop
    assert stage_on(sched, date(2026, 8, 1)) not in (None, "harvested")
    # Each archived image carries the stage of its own date, not the run's latest stage.
    stages = {r.observed_on.isoformat(): r.stage for r in store.rasters.for_parcel(farm.parcel_id)}
    assert stages and all(s != "harvested" for d, s in stages.items() if d < "2026-12-10")
