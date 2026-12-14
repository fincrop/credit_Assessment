"""P5: village soil water capacity (S2), drought panel (S3 + S13) and water adequacy (S14).

Earth Engine is stubbed; the soil equations and the indicators are checked on known inputs.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

pytest.importorskip("fi_core.knowledge")

from src.raster import engine  # noqa: E402
from src.raster import soil  # noqa: E402
from src.raster import stress as st  # noqa: E402
from src.raster import village_drought as vd  # noqa: E402

START = date(2026, 6, 1)


# ── S2 soil ────────────────────────────────────────────────────────────────
def test_saxton_rawls_separates_black_soil_from_sandy_loam():
    wp_b, fc_b = soil.saxton_rawls(30, 39, 2.0)            # clay loam / black soil
    wp_s, fc_s = soil.saxton_rawls(60, 15, 1.0)            # sandy loam
    assert (round(wp_b, 3), round(fc_b, 3)) == (0.238, 0.372)
    assert (round(wp_s, 3), round(fc_s, 3)) == (0.097, 0.195)
    assert fc_b - wp_b > fc_s - wp_s


def test_awc_profile_and_fallbacks(tmp_path, monkeypatch):
    prof = {0: {"clay": 36.5, "sand": 32.2, "oc": 1.87}, 10: {"clay": 36.9, "sand": 31.5, "oc": 2.0},
            30: {"clay": 39.2, "sand": 30.2, "oc": 1.5}, 60: {"clay": 40.4, "sand": 29.4, "oc": 0.4},
            100: {"clay": 40.5, "sand": 29.2, "oc": 0.14}}
    assert soil.awc_mm(prof) == 132.9                       # Rajkot cropland, OpenLandMap (Dec 2026 probe)
    assert soil.awc_mm({0: prof[0]}) is None                # missing depths: no value

    import src.raster.fetch as fetch
    monkeypatch.setattr(fetch, "_ee", lambda: type("EE", (), {"Geometry": type("G", (), {"Rectangle": staticmethod(lambda b: b)})}))
    calls = []
    monkeypatch.setattr(soil, "_profile_from_ee", lambda ee, region: calls.append(1) or prof)
    grid = type("Grid", (), {"lonlat_bounds": lambda self: (70.7, 22.2, 70.8, 22.3)})()
    got = soil.village_awc(grid, tmp_path)
    assert got["awc_mm"] == 132.9 and got["source"] == "OLM-TEXTURE+SAXTON-RAWLS-2006"
    assert soil.village_awc(grid, tmp_path)["awc_mm"] == 132.9 and calls == [1]       # cached: one pull

    monkeypatch.setattr(soil, "_profile_from_ee", lambda ee, region: {d: {"clay": 0, "sand": 100, "oc": 0} for d in soil.DEPTHS_CM})
    assert soil.village_awc(grid, tmp_path / "sand") is None                          # not sane: default stays

    def boom(ee, region):
        raise RuntimeError("no Earth Engine")
    monkeypatch.setattr(soil, "_profile_from_ee", boom)
    assert soil.village_awc(grid, tmp_path / "fail") is None


# ── S14 fluxes ─────────────────────────────────────────────────────────────
def _rain_et0(n=90):
    rain = {START + timedelta(days=i): (40.0 if i % 11 == 0 else 0.0) for i in range(n)}
    et0 = {START + timedelta(days=i): 5.0 for i in range(n)}
    return rain, et0


def test_fluxes_reproduce_the_bucket_exactly():
    rain, et0 = _rain_et0()
    end = START + timedelta(days=89)
    old = st.water_balance(rain, et0, START, end, awc_mm=150.0, kc=0.8)
    flux = st.water_balance_fluxes(rain, et0, START, end, awc_mm=150.0, kc=0.8)
    assert {d: f["frac"] for d, f in flux.items()} == old
    assert all(0 <= f["aet"] <= f["demand"] + 1e-9 for f in flux.values())


def test_mai_falls_in_a_dry_month():
    rain, et0 = _rain_et0()
    end = START + timedelta(days=89)
    wet = st.water_balance_fluxes(rain, et0, START, end, awc_mm=150.0, kc=0.8)
    dry = st.water_balance_fluxes({d: 0.0 for d in rain}, et0, START, end, awc_mm=150.0, kc=0.8)
    assert vd.mai(dry, end) < vd.mai(wet, end)
    assert vd.mai(dry, end) < 50


# ── S3 + S13 panel ─────────────────────────────────────────────────────────
def test_spi_sign_and_limits():
    rng = np.random.default_rng(7)
    hist = list(rng.gamma(4.0, 50.0, 30))
    med = float(np.median(hist))
    assert abs(vd.spi(hist, med)) < 0.3
    assert vd.spi(hist, min(hist) * 0.3) < -1.5
    assert vd.spi(hist, max(hist) * 1.5) > 1.5
    assert vd.spi(hist[:10], med) is None                    # too short a record


def test_dry_spell_and_vci():
    rain = {START + timedelta(days=i): (0.0 if 10 <= i < 32 else 5.0) for i in range(60)}
    assert vd.longest_dry_spell(rain, START, START + timedelta(days=59)) == 22
    vc = {"current": [0.3, 0.4, None], "normal_min": [0.2, 0.3, 0.3], "normal_max": [0.6, 0.7, 0.7]}
    assert vd.vci(vc) == 25.0                                # latest bin with a value: (0.4-0.3)/(0.7-0.3)


def test_panel_keeps_indicators_separate():
    rng = np.random.default_rng(3)
    base = {"season": list(rng.gamma(9, 60, 30)), "d30": list(rng.gamma(4, 40, 30)), "d90": list(rng.gamma(6, 60, 30))}
    hist = {"base": base, "current": {"season": float(np.mean(base["season"])) * 0.3,
                                      "d30": 5.0, "d90": float(np.median(base["d90"]))},
            "base_years": "1991-2020"}
    rain = {START + timedelta(days=i): (0.0 if i >= 40 else 8.0) for i in range(70)}
    et0 = {d: 5.0 for d in rain}
    end = START + timedelta(days=69)
    flux = st.water_balance_fluxes(rain, et0, START, end, awc_mm=150.0, kc=0.8)
    p = vd.panel(hist, rain, flux, {"current": [0.5], "normal_min": [0.2], "normal_max": [0.7]}, START, end)
    ind = p["indicators"]
    assert set(ind) == {"rain_deviation_pct", "spi_1", "spi_3", "dry_spell_days", "vci_pct", "soil_water_pct", "mai_pct"}
    assert ind["rain_deviation_pct"]["status"] == "alert"        # -70 %
    assert ind["spi_1"]["status"] == "alert" and ind["spi_3"]["status"] == "normal"
    assert ind["dry_spell_days"]["value"] == 30 and ind["dry_spell_days"]["status"] == "alert"
    assert ind["vci_pct"]["value"] == 60.0 and ind["vci_pct"]["status"] == "normal"
    assert "score" not in p and all("status" in v and "source" in v for v in ind.values())
    none = vd.panel(None, {}, {}, None, START, end)
    assert all(v["status"] == "unavailable" for v in none["indicators"].values())


# ── engine and updater ─────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def built(tmp_path_factory):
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


def test_engine_uses_the_soil_map_and_says_so(built, monkeypatch, tmp_path):
    req, inputs = built
    monkeypatch.setattr(soil, "village_awc", lambda grid, cache=None: {"awc_mm": 95.0, "source": soil.SOURCE})
    base = engine.VillageRequest(**{**req.__dict__, "out_dir": None, "curves": None, "detail": True,
                                    "cache_root": tmp_path})
    plain = engine.run(base, inputs, progress=lambda m: None)
    soiled = engine.run(engine.VillageRequest(**{**base.__dict__, "soil_map": True}), inputs, progress=lambda m: None)
    assert plain["knowledge"]["water_balance"]["scope"] == "default"
    wb = soiled["knowledge"]["water_balance"]
    assert (wb["awc_mm"], wb["scope"], wb["status"]) == (95.0, "soil_map", "data")
    assert "aet" in soiled["weather"]["days"][-1] and "aet" not in plain["weather"]["days"][-1]
    sw_plain = [d["soil_water"] for d in plain["weather"]["days"]]
    sw_soil = [d["soil_water"] for d in soiled["weather"]["days"]]
    assert sw_plain != sw_soil                                     # a smaller bucket empties differently


def test_updater_water_adequacy():
    from farm_monitoring.state_updater import water_adequacy

    days = [{"date": (START + timedelta(days=i)).isoformat(), "aet": 3.0 if i < 30 else 1.0, "demand": 4.0}
            for i in range(60)]
    doc = {"weather": {"days": days},
           "knowledge": {"water_balance": {"awc_mm": 133.0, "kc": 0.8, "scope": "soil_map", "source": "X"}}}
    out = water_adequacy(START, START + timedelta(days=59), doc)
    assert out["wrsi_pct"] == 50.0 and out["mai_4w_pct"] == 25.0
    assert out["awc_mm"] == 133.0 and out["awc_scope"] == "soil_map"
    assert water_adequacy(None, START, doc)["wrsi_pct"] is None
