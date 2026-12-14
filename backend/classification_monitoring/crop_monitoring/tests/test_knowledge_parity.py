"""WP1.6 parity: the Knowledge Library holds exactly today's hard-coded knowledge.

Resolved for the legacy default zone (Marathwada), every constant the engine,
sowing model, library priors and crop calendar use today must come back
unchanged. When WP1.7 routes the engine through the library, this is what keeps
Marathwada output byte-identical. If a constant is changed on purpose, change
the pack too; if a pack is changed, this test says which constant moved.

The point engine's library priors were frozen to tests/golden/legacy_library_priors.json
when the point engine was retired (P4, Dec 2026); the parity check reads that file.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("fi_core.knowledge")

import src._bootstrap  # noqa: E402,F401  (backend on sys.path)
from crop_analysis.crop_calendar import CALENDAR, PERENNIAL  # noqa: E402
from fi_core.knowledge import LEGACY_DEFAULT_ZONE, default_library  # noqa: E402
from src.raster import engine as eng  # noqa: E402
from src.raster import reference as rf  # noqa: E402
from src.raster import sowing as sw  # noqa: E402

LIB = default_library()
LEGACY = json.loads((Path(__file__).parent / "golden" / "legacy_library_priors.json").read_text(encoding="utf-8"))
PRIORS = LEGACY["priors"]


def _season_for(crop: str) -> str:
    if crop in PERENNIAL or (crop in PRIORS and PRIORS[crop]["perennial"]):
        return "perennial"
    return CALENDAR[crop][0].name


def _resolve(crop: str, season: str):
    r = LIB.resolve(crop, zone_id=LEGACY_DEFAULT_ZONE, season=season)
    assert r.crop == crop, f"{crop} did not resolve"
    return r


@pytest.mark.parametrize("crop", sorted(CALENDAR))
def test_calendar_windows(crop):
    for w in CALENDAR[crop]:
        cal = _resolve(crop, w.name).block("calendar")
        assert tuple(cal["sow_months"]) == w.sow
        assert tuple(cal["peak_months"]) == w.peak
        if w.name in eng.SEASON_START:
            assert tuple(cal["monitor_start"]) == eng.SEASON_START[w.name]


@pytest.mark.parametrize("crop", sorted(PRIORS))
def test_priors(crop):
    p = PRIORS[crop]
    r = _resolve(crop, _season_for(crop))
    st, cal, phy = r.block("stages"), r.block("calendar"), r.block("physiology")
    assert [list(b) for b in st["bands"]] == p["stages"]
    assert [st["base_temp_c"], st["opt_temp_c"], st["ceiling_temp_c"], st["heat_tmax_c"]] == p["temps"]
    assert [st["emergence_ndvi"], st["emergence_lag_days"], st["tau_peak"]] == p["emergence"]
    assert list(cal["season_days"]) == p["season_days"]
    assert [phy["rue"], phy["harvest_index"], phy["cover_max"], phy["residue_cover"],
            phy["rainfed_kharif"], phy["perennial"]] == p["physiology"]
    assert r.block("yield_prior")["default_t_ha"] == p["default_t_ha"]


@pytest.mark.parametrize("crop", sorted(rf.load_curves()))
def test_curves_used_today(crop):
    today = rf.load_curves()[crop]
    c = _resolve(crop, _season_for(crop)).block("curves")["ndvi"]
    assert rf.CropCurve(crop=crop, source=c["curve_source"], **{
        k: c[k] for k in ("t_rise", "k_rise", "t_fall", "k_fall", "base", "peak", "perennial", "n_fields")
    }) == today


def test_groups():
    rebuilt: dict[str, list[str]] = {}
    for crop in rf.GROUP_OF:
        g = _resolve(crop, "perennial" if crop in PERENNIAL else "kharif").block("grouping")
        rebuilt.setdefault(g["group"], []).append(crop)
    assert {g: sorted(c) for g, c in rebuilt.items()} == {g: sorted(c) for g, c in rf.GROUPS.items()}


@pytest.mark.parametrize("crop", sorted(c for c in CALENDAR if any(w.name == "kharif" for w in CALENDAR[c])))
def test_sowing_lags_and_onset_rule(crop):
    r = _resolve(crop, "kharif")
    st, rule = r.block("stages"), r.block("calendar")["onset_rule"]
    assert st["optical_sos_lag_days"] == sw.OPTICAL_SOS_LAG.get(crop, sw.OPTICAL_SOS_LAG["default"])
    assert st["radar_lag_days"] == sw.RADAR_LAG.get(crop, sw.RADAR_LAG["default"])
    assert tuple(rule["search_from"]) == sw.ONSET_SEARCH_FROM
    assert tuple(rule["search_to"]) == sw.ONSET_SEARCH_TO
    assert (rule["threshold_mm"], rule["dry_spell_days"], rule["dry_day_mm"], rule["rainfed_lag_max_days"]) == \
        (sw.ONSET_MM, sw.DRY_SPELL_DAYS, sw.DRY_DAY_MM, sw.RAINFED_LAG_MAX)


def test_harvest_rules_match_pre_library_engine():
    """The pre-library engine hard-coded: cotton 140-240 DAS clipped to 1 Oct..31 Jan;
    everything else end of season +/- 12 days. Expected dates are literal."""
    from datetime import date
    cotton = _resolve("Cotton", "kharif").block("harvest")
    assert (cotton["kind"], cotton["first_pick_das"], cotton["last_pick_das"],
            cotton["earliest_month_day"], cotton["latest_month_day"]) == \
        ("multi_pick", 140, 240, [10, 1], [1, 31])
    curves = rf.load_curves()
    # 20 Jun + 140 d = 7 Nov; 20 Jun + 240 d = 15 Feb, clipped to 31 Jan.
    assert eng._harvest_window("Cotton", date(2026, 6, 20), 1.0, curves["Cotton"]) == {
        "kind": "multi_pick", "start": "2026-11-07", "end": "2027-01-31"}
    # 1 Apr + 140 d = 19 Aug, clipped up to 1 Oct.
    assert eng._harvest_window("Cotton", date(2026, 4, 1), 1.0, curves["Cotton"])["start"] == "2026-10-01"
    soy = _resolve("Soyabean", "kharif").block("harvest")
    assert soy == {"source": "LEGACY-ENGINE", "status": "draft", "kind": "single", "window_half_days": 12}
    sd = curves["Soyabean"].season_days
    from datetime import timedelta
    sow = date(2026, 6, 20)
    assert eng._harvest_window("Soyabean", sow, 1.0, curves["Soyabean"]) == {
        "kind": "single", "start": (sow + timedelta(days=int(sd - 12))).isoformat(),
        "end": (sow + timedelta(days=int(sd + 12))).isoformat()}
