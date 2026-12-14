"""WP1.7: the raster engine reads crop knowledge from the Knowledge Library.

* Golden: with no zone (legacy default = Marathwada) the synthetic village
  output equals the run recorded BEFORE the engine was routed through the
  library (tests/golden/raster_synthetic_village_mh.json). Only the new
  ``knowledge`` provenance key and the new ``risk`` windows are added. Regenerate the golden file only for a
  deliberate behaviour change, and say why in the change notes.
* Zones: the same village run as North Saurashtra uses that zone's knowledge
  (no Marathwada multi-pick rule) and reports it.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("fi_core.knowledge")

from src.raster import engine, reference  # noqa: E402
from src.raster import knowledge as kn  # noqa: E402

GOLDEN = Path(__file__).parent / "golden" / "raster_synthetic_village_mh.json"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """Synthetic village inputs from test_raster_engine, run lazily per variant."""
    import test_raster_engine as tre

    captured = {}
    orig = engine.run

    def capture(req, inputs=None, progress=lambda m: None):
        captured["req"], captured["inputs"] = req, inputs
        return {"records": []}

    engine.run = capture
    try:
        tre.village.__pytest_wrapped__.obj(tmp_path_factory)
    finally:
        engine.run = orig
    return captured["req"], captured["inputs"]


def _run(built, **changes):
    req, inputs = built
    r = engine.VillageRequest(**{**req.__dict__, "out_dir": None, "curves": None, **changes})
    return engine.run(r, inputs, progress=lambda m: None)


def _normalise(doc):
    return json.loads(json.dumps(doc, default=str, sort_keys=True))


def test_legacy_zone_output_equals_pre_library_golden(built):
    doc = _normalise(_run(built))
    knowledge = doc.pop("knowledge")
    risk = doc.pop("risk")                     # new output (risk windows); adds, changes nothing
    for r in doc["records"]:                   # P8 (S9): sowing evidence per field; adds, changes nothing
        assert "cues" in r.pop("sowing_evidence")
    assert doc == json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert set(risk) == {"note", "fields_with_active", "active_by_agent", "by_field"}
    assert knowledge["zone_id"] == "MH-marathwada"
    assert knowledge["crops"]["Cotton"]["scopes"] == ["Cotton@national:national", "Cotton@zone:MH-marathwada"]


def test_saurashtra_zone_uses_its_own_knowledge(built):
    doc = _run(built, zone_id="GJ-north-saurashtra")
    assert doc["knowledge"]["zone_id"] == "GJ-north-saurashtra"
    cotton = doc["knowledge"]["crops"]["Cotton"]
    assert cotton["scopes"] == ["Cotton@national:national", "Cotton@zone:GJ-north-saurashtra"]
    assert cotton["readiness"] == "L1"                              # draft, unreviewed
    windows = [r["harvest"].get("window") for r in doc["records"] if r["crop"] == "Cotton"
               and r["stage"] not in ("disputed",) and r["harvest"].get("window")]
    # Saurashtra picking ends in December (AgriBegri calendar), not January as in Marathwada.
    assert windows and all(w["kind"] == "multi_pick" and w["end"] <= "2026-12-31" for w in windows)
    zones = [z for z in doc["zones"] if z["crop"] == "Cotton"]
    assert all(z["harvest"]["note"] == "Cotton is picked several times, October to December." for z in zones)
    # No local onset rule in the zone pack: the generic agronomic onset, softly applied.
    assert doc["knowledge"]["onset_rule"]["source"] == "generic:agronomic_onset"
    assert doc["knowledge"]["onset_rule"]["prior_floor"] > 0


def test_engine_knowledge_reads():
    kb = kn.EngineKnowledge("kharif")
    assert kb.zone_id == "MH-marathwada"
    assert kb.sow_months("Cotton") == (5, 7)
    assert kb.sow_months("Unknown") == (6, 7)                 # pre-library fallback
    assert kb.sow_months("Wheat") == (6, 7)                   # rabi crop on a kharif run: fallback, as before
    assert kb.monitor_start({"Cotton", "Unknown"}) == (5, 1)
    groups = kb.groups(kb.curves())
    assert {g: sorted(c) for g, c in groups.items()} == {g: sorted(c) for g, c in reference.GROUPS.items()}

    rabi = kn.EngineKnowledge("rabi")
    assert rabi.sow_months("Wheat") == (10, 12)
    assert rabi.monitor_start({"Wheat"}) == (9, 15)
    assert set(rabi.curves()) == set(kb.curves())            # crop-wide curves survive out of season
    assert kb.curves() == reference.load_curves()


# ---------------------------------------------------------------- rabi path (WP1.9)
RABI_CURVES = {   # test fixtures only: the shipped library has no rabi curves until WP1.10
    "Wheat": dict(t_rise=30, k_rise=0.12, t_fall=105, k_fall=0.10, base=0.18, peak=0.78),
    "Gram": dict(t_rise=22, k_rise=0.15, t_fall=78, k_fall=0.13, base=0.18, peak=0.66),
}
RABI_GROUP = {"Wheat": "rabi_cereal", "Gram": "rabi_pulse"}


@pytest.fixture()
def rabi_library(monkeypatch):
    from fi_core.knowledge import Library, Pack, default_library
    base = default_library()
    extra = [Pack.model_validate({
        "crop": crop, "level": "zone", "scope_id": "MH-marathwada",
        "common": {"curves": {"source": "test", "status": "draft",
                              "ndvi": {**c, "curve_source": "test_rabi"}}},
        "seasons": {"rabi": {"grouping": {"source": "test", "status": "draft", "group": RABI_GROUP[crop]}}},
    }) for crop, c in RABI_CURVES.items()]
    lib = Library(base.packs + extra, base.zones, base.aliases)
    monkeypatch.setattr(kn, "default_library", lambda: lib)
    return lib


def _rabi_village():
    import numpy as np
    from datetime import timedelta
    from src.raster.weather import WeatherDay
    from src.raster.grid import field_masks, grid_for
    from src.raster.stack import SceneStack

    rng = np.random.default_rng(11)
    lon0, lat0, side = 76.85, 18.80, 0.0009
    fields, truth = [], {}
    for i in range(16):
        crop = "Wheat" if i < 10 else "Gram"
        sow = (date(2026, 11, 8) if crop == "Wheat" else date(2026, 10, 30)) + timedelta(days=int(rng.integers(-4, 5)))
        x, y0 = lon0 + (i % 6) * (side + 0.0002), lat0 + (i // 6) * (side + 0.0002)
        geom = {"type": "Polygon", "coordinates": [[[x, y0], [x + side, y0], [x + side, y0 + side],
                                                    [x, y0 + side], [x, y0]]]}
        fid = f"r{i:02d}"
        truth[fid] = (crop, sow)
        fields.append({"field_id": fid, "crop": crop, "geometry": geom, "area_ha": 0.9,
                       "classification": {"status": "confirmed", "p_top1": 0.8, "margin": 0.5}})
    grid = grid_for([f["geometry"] for f in fields], pad_m=60)
    masks = field_masks(grid, fields)

    def ndvi_of(fid, d):
        crop, sow = truth[fid]
        c = reference.CropCurve(crop=crop, **RABI_CURVES[crop])
        das = (d - sow).days
        return float(c.base if das < 0 else c.value(np.array([das]))[0])

    s2_dates = [date(2026, 9, 3) + timedelta(days=5 * k) for k in range(40)]
    H, W = grid.shape
    bands = {b: np.full((len(s2_dates), H, W), np.nan, np.float32)
             for b in ("B2", "B3", "B4", "B5", "B6", "B7", "B8", "B11", "B12")}
    for t, d in enumerate(s2_dates):
        ndvi = np.full((H, W), 0.15, np.float32)
        for fid, m in masks.items():
            ndvi[m.full] = ndvi_of(fid, d)
        ndvi = ndvi + rng.normal(0, 0.01, ndvi.shape).astype(np.float32)
        red = np.full((H, W), 0.08, np.float32)
        nir = red * (1 + ndvi) / (1 - ndvi)
        bands["B4"][t], bands["B8"][t] = red, nir
        bands["B2"][t], bands["B3"][t] = 0.05, 0.07
        bands["B5"][t] = (red + nir) / 2.2
        bands["B6"][t] = bands["B7"][t] = nir * 0.95
        bands["B11"][t] = 0.30 - 0.2 * ndvi
        bands["B12"][t] = 0.22 - 0.15 * ndvi
    s2 = SceneStack("s2", grid, s2_dates, bands, [{} for _ in s2_dates])

    s1_dates = [date(2026, 9, 4) + timedelta(days=6 * k) for k in range(32)]
    vh = np.full((len(s1_dates), H, W), 10 ** (-22.5 / 10), np.float32)
    vv = np.full((len(s1_dates), H, W), 10 ** (-12.0 / 10), np.float32)
    for t, d in enumerate(s1_dates):
        for fid, m in masks.items():
            g = min(max(ndvi_of(fid, d) - 0.18, 0) / 0.6, 1.0)
            vh_db, cr_db = -22.5 + 11.0 * g, -10.5 + 4.7 * g
            vh[t][m.full] = 10 ** (vh_db / 10)
            vv[t][m.full] = 10 ** ((vh_db - cr_db) / 10)
    s1 = SceneStack("s1", grid, s1_dates, {"VV": vv, "VH": vh},
                    [{"pass": "DESCENDING", "relative_orbit": 63} for _ in s1_dates])

    weather, d = [], date(2026, 3, 1)
    while d <= date(2027, 3, 15):
        monsoon = date(2026, 6, 10) <= d <= date(2026, 9, 20) and (d - date(2026, 6, 10)).days % 2 == 0
        rain = 14.0 if monsoon else 0.0
        weather.append(WeatherDay(date=d, rain_p50=rain, rain_p10=rain, rain_p90=rain,
                                  tmean=22.0, tmax=29.0, tmin=13.0, et0=3.5))
        d += timedelta(days=1)
    return fields, truth, engine.Inputs(grid, s2, None, s1, weather)


def test_rabi_run_sows_across_the_new_year_without_kharif_knowledge(rabi_library):
    fields, truth, inputs = _rabi_village()
    req = engine.VillageRequest(fields=fields, year=2026, as_of=date(2027, 2, 20), season="rabi",
                                name="synthetic_rabi")
    doc = engine.run(req, inputs, progress=lambda m: None)

    onset = doc["knowledge"]["onset_rule"]
    assert onset["anchors_sowing"] is False            # rabi sowing does not follow the monsoon

    wheat_stages = {b[2] for b in kn.EngineKnowledge("rabi").stage_bands("Wheat")}
    errors = []
    for r in doc["records"]:
        crop, sow = truth[r["field_id"]]
        s = r["sowing"]
        assert s["status"] in ("estimated", "insufficient_evidence"), (r["field_id"], s)
        if s["status"] == "estimated":
            got = date.fromisoformat(s["date"])
            assert date(2026, 10, 1) <= got <= date(2026, 12, 31)
            errors.append(abs((got - sow).days))
        assert (r.get("crop_group") or {}).get("best_group") in (None, "rabi_cereal", "rabi_pulse")
        if crop == "Wheat" and r["stage"] not in ("disputed",):
            assert r["stage"] in wheat_stages | {"harvested"}, r["stage"]
            assert r["harvest"]["window"]["kind"] == "single"
    assert errors and sorted(errors)[len(errors) // 2] <= 10      # median sowing error within 10 days
    decided = [r["crop_group"]["group"] for r in doc["records"] if (r.get("crop_group") or {}).get("group")]
    assert decided and all(g in ("rabi_cereal", "rabi_pulse") for g in decided)


def test_kharif_groups_exclude_rabi_and_rabi_excludes_perennial(rabi_library):
    kh = kn.EngineKnowledge("kharif")
    rb = kn.EngineKnowledge("rabi")
    curves = kh.curves()
    assert "Wheat" in curves and "Gram" in curves
    assert {g for g in kh.groups(curves)} == set(reference.GROUPS)
    assert {g: sorted(c) for g, c in rb.groups(curves).items()} == {"rabi_cereal": ["Wheat"], "rabi_pulse": ["Gram"]}


def test_onset_rule_is_zone_data():
    from src.raster import sowing as sw
    kb = kn.EngineKnowledge("kharif")
    rule, anchored, source = kb.onset({"Cotton", "Soyabean"})
    assert anchored and source == "zone:MH-marathwada" and rule == sw.DEFAULT_ONSET_RULE
    gj_rule, gj_anchored, gj_source = kn.EngineKnowledge("kharif", "GJ-north-saurashtra").onset({"Cotton"})
    assert gj_anchored and gj_source == "generic:agronomic_onset" and gj_rule == sw.GENERIC_ONSET_RULE
    # A north-east-monsoon style rule: October search, 50 mm threshold.
    ne = sw.OnsetRule(search_from=(10, 1), search_to=(12, 15), threshold_mm=50.0)
    rain = {date(2026, 10, 1) + __import__("datetime").timedelta(days=k): (12.0 if k >= 20 else 0.0)
            for k in range(60)}
    o = sw.monsoon_onset(rain, 2026, ne)
    assert o.date == date(2026, 10, 25) and "since 1 October" in o.note


def test_harvest_window_rule_shapes():
    curve = reference.load_curves()["Cotton"]
    rule = {"kind": "multi_pick", "first_pick_das": 150, "last_pick_das": 200}
    w = kn.harvest_window(rule, date(2027, 6, 20), 1.0, curve)
    assert w == {"kind": "multi_pick", "start": "2027-11-17", "end": "2028-01-06"}   # no clipping set
    single = kn.harvest_window(None, date(2027, 6, 20), 1.0, curve)
    assert single["kind"] == "single"
    # Same-year cut-off (Saurashtra, 31 Dec) vs next-year cut-off (Marathwada, 31 Jan).
    gj = {"kind": "multi_pick", "first_pick_das": 140, "last_pick_das": 240,
          "earliest_month_day": [10, 1], "latest_month_day": [12, 31]}
    assert kn.harvest_window(gj, date(2027, 6, 20), 1.0, curve) == \
        {"kind": "multi_pick", "start": "2027-11-07", "end": "2027-12-31"}
    mh = {**gj, "latest_month_day": [1, 31]}
    assert kn.harvest_window(mh, date(2027, 6, 20), 1.0, curve)["end"] == "2028-01-31"
