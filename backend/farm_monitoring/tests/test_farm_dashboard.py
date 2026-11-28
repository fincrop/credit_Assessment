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
    assert palettes.legend("stress_class")["classes"][0]["color"] == "#2E9B4A"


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
