"""P1 / S1 (docs/deep-research-report-reviewed.md section 6.2): region and crop constants that
lived in engine modules now come from the Knowledge Library, with unchanged values.

* Yield reproductive windows (was yield_index.REPRODUCTIVE_WINDOW) -> pack yield_prior.reproductive_das.
* Village bucket AWC and Kc (was stress.water_balance defaults) -> fi_knowledge site/water_balance.yaml.
Both are reported in the run's knowledge provenance, so the console can show where they came from.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

pytest.importorskip("fi_core.knowledge")

from src.raster import knowledge as kn  # noqa: E402
from src.raster import stress as st  # noqa: E402
from src.raster import yield_index as yi  # noqa: E402

# The pre-P1 module constant, frozen.
OLD_WINDOWS = {"Cotton": (60, 150), "Soyabean": (40, 90), "Tur": (90, 170), "Maize": (45, 95), "Jowar": (50, 100)}
OLD_DEFAULT = (40, 110)


@pytest.mark.parametrize("zone", [None, "national", "GJ-north-saurashtra"])
@pytest.mark.parametrize("season", ["kharif", "rabi"])
def test_yield_windows_unchanged(zone, season):
    kb = kn.EngineKnowledge(season, zone_id=zone) if zone else kn.EngineKnowledge(season)
    for crop, window in OLD_WINDOWS.items():
        got, source = kb.yield_window(crop)
        assert got == window, (crop, zone, season)
        assert source == "pack:national:national"            # one national value, as before
    for crop in ("Groundnut", "Cumin", "Castor", "Wheat", "Gram", "Unknown"):
        got, source = kb.yield_window(crop)
        assert got == OLD_DEFAULT and source == "generic_default", crop
    assert yi.DEFAULT_WINDOW == OLD_DEFAULT


@pytest.mark.parametrize("zone", [None, "national", "GJ-north-saurashtra"])
def test_water_bucket_defaults_unchanged(zone):
    kb = kn.EngineKnowledge("kharif", zone_id=zone) if zone else kn.EngineKnowledge("kharif")
    wb = kb.water_balance()
    assert (wb["awc_mm"], wb["kc"]) == (150, 0.8)
    assert wb["scope"] == "default" and wb["status"] == "template" and wb["source"] == "LEGACY-WATER-BUCKET"


def test_bucket_with_knowledge_values_equals_the_old_default_bucket():
    """Same numbers as the pre-P1 call water_balance(rain, et0, start, end) with its 150 / 0.8 defaults."""
    start = date(2026, 6, 1)
    rain = {start + timedelta(days=i): (30.0 if i % 9 == 0 else 0.0) for i in range(60)}
    et0 = {start + timedelta(days=i): 4.5 for i in range(60)}
    wb = kn.EngineKnowledge("kharif").water_balance()
    new = st.water_balance(rain, et0, start, start + timedelta(days=59), awc_mm=wb["awc_mm"], kc=wb["kc"])
    old = st.water_balance(rain, et0, start, start + timedelta(days=59), awc_mm=150.0, kc=0.8)
    assert new == old


def test_bucket_needs_explicit_place_values():
    with pytest.raises(TypeError):
        st.water_balance({}, {}, date(2026, 6, 1), date(2026, 6, 2))   # no hidden regional default


def test_provenance_reports_where_the_values_came_from():
    prov = kn.EngineKnowledge("kharif").provenance(["Cotton", "Groundnut"])
    assert prov["crops"]["Cotton"]["yield_window"] == {"das": [60, 150], "source": "pack:national:national"}
    assert prov["crops"]["Groundnut"]["yield_window"] == {"das": [40, 110], "source": "generic_default"}
    assert prov["water_balance"]["awc_mm"] == 150 and prov["water_balance"]["scope"] == "default"


def test_site_overrides_resolve_zone_then_state(monkeypatch):
    from fi_core.knowledge import site

    default, _ = site._water_balance_table()
    overrides = (
        site._Override(level="state", scope_id="Gujarat", source="TEST", status="draft", awc_mm=90, kc=0.75),
        site._Override(level="zone", scope_id="GJ-north-saurashtra", source="TEST", status="draft", awc_mm=80, kc=0.7),
    )
    monkeypatch.setattr(site, "_water_balance_table", lambda: (default, overrides))
    assert site.water_balance(state="gujarat")["awc_mm"] == 90
    assert site.water_balance(state="Gujarat", zone_id="GJ-north-saurashtra")["scope"] == "zone:GJ-north-saurashtra"
    assert site.water_balance(state="Maharashtra")["scope"] == "default"
