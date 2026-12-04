"""Knowledge Library: schema, aliases, zones, resolver and readiness (WP1.2-1.5).

Synthetic libraries pin the merge and readiness rules; the last tests load the
real shipped library.
"""
from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from fi_core.knowledge import AmbiguousSeason, Library, Pack, default_library
from fi_core.knowledge.aliases import Aliases
from fi_core.knowledge.zones import Zone, Zones

ALIASES = Aliases({"Cotton": ["kapas"], "Gram": ["chickpea", "chana"], "Rice": ["paddy"],
                   "Castor": ["arandi"], "Soyabean": ["soybean"]})
ZONES = Zones(
    [Zone("GJ-ns", "North Saurashtra", "narp", "Gujarat", "Gujarat Plains and Hills", "s", "draft"),
     Zone("GJ-ss", "South Saurashtra", "narp", "Gujarat", "Gujarat Plains and Hills", "s", "draft")],
    [{"state": "Gujarat", "district": "Rajkot", "district_aliases": "", "taluka": "", "zone_id": "GJ-ns"},
     {"state": "Gujarat", "district": "Rajkot", "district_aliases": "", "taluka": "Gondal", "zone_id": "GJ-ss"}],
)
BANDS = [[0.0, 0.3, "vegetative"], [0.3, 0.6, "flowering"], [0.6, 1.01, "maturity"]]


def _blk(status="draft", **fields):
    return {"source": "test", "status": status, **fields}


def national_cotton(status="draft"):
    return {
        "crop": "Cotton", "level": "national", "scope_id": "national",
        "common": {
            "calendar": _blk(status, season_days=[150, 180, 210]),
            "stages": _blk(status, bands=BANDS, base_temp_c=15.0, optical_sos_lag_days=21),
            "curves": _blk("template", ndvi=dict(t_rise=48, k_rise=0.09, t_fall=175, k_fall=0.06,
                                                 base=0.18, peak=0.76, curve_source="parametric_default")),
        },
        "seasons": {"kharif": {"calendar": _blk(status, sow_months=[5, 7], peak_months=[8, 11])}},
    }


def lib(*packs):
    return Library([Pack.model_validate(p) for p in packs], ZONES, ALIASES)


# ---------------------------------------------------------------- aliases
def test_aliases_map_every_spelling_to_one_key():
    assert ALIASES.canonical_name("Chickpea") == "Gram"
    assert ALIASES.canonical_name(" CHANA ") == "Gram"
    assert ALIASES.canonical_name("soy-bean") == "Soyabean"
    assert ALIASES.canonical_name("Cotton") == "Cotton"
    assert ALIASES.canonical_name("tomato") is None
    assert ALIASES.canonical_name("") is None


def test_alias_conflict_fails_load():
    with pytest.raises(ValueError):
        Aliases({"Gram": ["chana"], "Tur": ["chana"]})


# ---------------------------------------------------------------- schema
def test_unknown_key_is_rejected():
    bad = national_cotton()
    bad["common"]["stages"]["bnads"] = BANDS
    with pytest.raises(ValidationError):
        Pack.model_validate(bad)


def test_stage_bands_must_be_contiguous():
    bad = national_cotton()
    bad["common"]["stages"]["bands"] = [[0.0, 0.3, "a"], [0.4, 1.01, "b"]]
    with pytest.raises(ValidationError):
        Pack.model_validate(bad)


def test_multi_pick_needs_pick_days():
    bad = national_cotton()
    bad["common"]["harvest"] = _blk(kind="multi_pick")
    with pytest.raises(ValidationError):
        Pack.model_validate(bad)


def test_national_scope_must_match_level():
    bad = national_cotton()
    bad["scope_id"] = "GJ-ns"
    with pytest.raises(ValidationError):
        Pack.model_validate(bad)


def test_pack_crop_must_be_canonical():
    p = national_cotton()
    p["crop"] = "kapas"
    with pytest.raises(ValueError):
        lib(p)


# ---------------------------------------------------------------- zones
def test_district_and_taluka_override():
    assert ZONES.locate(state="gujarat", district="RAJKOT").zone_id == "GJ-ns"
    loc = ZONES.locate(state="Gujarat", district="Rajkot", taluka="Gondal")
    assert loc.zone_id == "GJ-ss" and loc.matched_by == "taluka"
    assert loc.scopes()[-1] == ("taluka", "GJ-ss/Gondal")


def test_unmapped_district_falls_back_to_state():
    loc = ZONES.locate(state="Gujarat", district="Kutch")
    assert loc.zone_id is None and loc.state == "Gujarat" and loc.matched_by == "state"
    assert ZONES.locate(state="Kerala").matched_by == "none"


# ---------------------------------------------------------------- resolver
def test_unknown_crop_and_missing_crop_abstain():
    L = lib(national_cotton())
    assert L.resolve("tomato", state="Gujarat").readiness_reason == "unknown_crop"
    r = L.resolve("arandi", state="Gujarat", district="Rajkot", season="kharif")
    assert r.crop == "Castor" and r.readiness == "L0" and r.readiness_reason == "crop_not_in_library"


def test_national_only_answer_is_L1_even_if_reviewed():
    r = lib(national_cotton("reviewed")).resolve("kapas", state="Gujarat", district="Rajkot", season="kharif")
    assert r.readiness == "L1" and r.readiness_reason == "required_blocks_not_local"
    assert r.block("calendar")["sow_months"] == [5, 7]
    assert r.block("calendar")["season_days"] == [150, 180, 210]   # common + season merged


def test_zone_pack_overrides_field_by_field():
    zone = {"crop": "Cotton", "level": "zone", "scope_id": "GJ-ns",
            "seasons": {"kharif": {"calendar": _blk("reviewed", sow_months=[6, 7])}}}
    r = lib(national_cotton(), zone).resolve("Cotton", state="Gujarat", district="Rajkot", season="kharif")
    cal = r.block("calendar")
    assert cal["sow_months"] == [6, 7]          # zone
    assert cal["peak_months"] == [8, 11]        # national, kept
    assert r.block_scope["calendar"] == "zone:GJ-ns"
    assert r.scopes_used == ("Cotton@national:national", "Cotton@zone:GJ-ns")


def test_weakest_field_sets_readiness():
    # Zone restates the calendar fully but only one stage field: the national
    # bands are still draft and national, so the answer stays L1.
    zone = {"crop": "Cotton", "level": "zone", "scope_id": "GJ-ns",
            "common": {"calendar": _blk("reviewed", season_days=[140, 165, 190]),
                       "stages": _blk("reviewed", optical_sos_lag_days=24)},
            "seasons": {"kharif": {"calendar": _blk("reviewed", sow_months=[6, 7], peak_months=[8, 10])}}}
    r = lib(national_cotton(), zone).resolve("Cotton", zone_id="GJ-ns", season="kharif")
    assert r.readiness == "L1"


def full_zone(status):
    return {"crop": "Cotton", "level": "zone", "scope_id": "GJ-ns",
            "common": {"calendar": _blk(status, season_days=[140, 165, 190]),
                       "stages": _blk(status, bands=BANDS, base_temp_c=15.6, optical_sos_lag_days=24)},
            "seasons": {"kharif": {"calendar": _blk(status, sow_months=[6, 7], peak_months=[8, 10])}}}


@pytest.mark.parametrize("status,validated,expected", [
    ("draft", False, "L1"), ("reviewed", False, "L2"),
    ("calibrated", False, "L3"), ("calibrated", True, "L4"), ("reviewed", True, "L2"),
])
def test_readiness_levels(status, validated, expected):
    r = lib(national_cotton(), full_zone(status)).resolve(
        "Cotton", zone_id="GJ-ns", season="kharif", validated=validated)
    assert r.readiness == expected


def test_season_inferred_from_date():
    rice = {"crop": "Rice", "level": "national", "scope_id": "national",
            "common": {"calendar": _blk(season_days=[100, 120, 150]), "stages": _blk(bands=BANDS)},
            "seasons": {"kharif": {"calendar": _blk(sow_months=[6, 8])},
                        "rabi": {"calendar": _blk(sow_months=[11, 1])}}}
    L = lib(rice)
    assert L.resolve("paddy", state="Gujarat", sowing_date=date(2027, 7, 5)).season == "kharif"
    assert L.resolve("paddy", state="Gujarat", sowing_date=date(2027, 12, 10)).season == "rabi"
    with pytest.raises(AmbiguousSeason):
        L.resolve("paddy", state="Gujarat")


def test_season_not_in_library_abstains():
    r = lib(national_cotton()).resolve("Cotton", state="Gujarat", season="rabi")
    assert r.readiness == "L0" and r.readiness_reason == "season_not_in_library"


def test_season_scale_delta_stretches_durations_and_curve():
    zone = {"crop": "Cotton", "level": "zone", "scope_id": "GJ-ns",
            "common": {"deltas": {"season_scale": 0.9}}}
    base = lib(national_cotton()).resolve("Cotton", zone_id="GJ-ns", season="kharif")
    r = lib(national_cotton(), zone).resolve("Cotton", zone_id="GJ-ns", season="kharif")
    assert r.block("calendar")["season_days"] == [135, 162, 189]
    assert r.block("curves")["ndvi"]["t_fall"] == pytest.approx(175 * 0.9)
    assert base.block("curves")["ndvi"]["t_fall"] == 175          # parent untouched
    assert r.version != base.version


def test_version_is_stable_for_same_knowledge():
    a = lib(national_cotton()).resolve("Cotton", zone_id="GJ-ns", season="kharif")
    b = lib(national_cotton()).resolve("kapas", zone_id="GJ-ns", season="kharif")
    assert a.version == b.version and len(a.version) == 16


# ---------------------------------------------------------------- shipped library
def test_shipped_library_loads_and_is_honest_about_rajkot():
    L = default_library()
    assert {"Cotton", "Groundnut", "Gram", "Wheat", "Castor", "Cumin"} <= set(L.crops())
    r = L.resolve("cotton", state="Gujarat", district="Rajkot", sowing_date=date(2027, 6, 24))
    assert r.location.zone_id == "GJ-north-saurashtra"
    assert r.season == "kharif"
    assert r.scopes_used == ("Cotton@national:national", "Cotton@zone:GJ-north-saurashtra")
    # Draft, unreviewed values and national stage bands: L1 until an agronomist signs off.
    assert r.readiness == "L1"


def test_perennial_crop_resolves_as_perennial_whatever_season_is_asked():
    r = default_library().resolve("sugarcane", zone_id="MH-marathwada", season="rabi")
    assert r.season == "perennial" and r.readiness != "L0"


def test_annual_crop_is_never_answered_as_perennial():
    # Potato (rabi only) asked for as perennial -- the engine's fallback chain does this
    # for a kharif-sown potato -- must not get perennial treatment (no curve, no stages).
    r = default_library().resolve("potato", state="Gujarat", season="perennial")
    assert r.readiness == "L0" and r.readiness_reason == "season_not_in_library"
    assert default_library().resolve("potato", state="Gujarat", season="rabi").readiness != "L0"


RAJKOT = dict(state="Gujarat", district="Rajkot")


def test_saurashtra_draft_packs_resolve_with_their_sources():
    L = default_library()
    expect = {  # crop, season -> (sow months, calendar source)
        ("Cotton", "kharif"): ([6, 7], "AGRIBEGRI-FARMER-MODEL"),
        ("Groundnut", "kharif"): ([6, 7], "KK-JAU-2006-GNUT-CROPGRO"),
        ("Wheat", "rabi"): ([11, 12], "KK-JAU-2017-WHEAT-DOS+KK-AAU-2003-WHEAT-MODEL"),
        ("Gram", "rabi"): ([10, 11], "KK-JAU-2022-GRAM-DOS+KK-JAU-2023-GRAM-THERMAL"),
        ("Cumin", "rabi"): ([10, 12], "KK-AAU-1994-CUMIN-WILT+KK-CCSHAU-2005-CUMIN-BLIGHT"),
        ("Castor", "kharif"): ([7, 8], "KK-MPKV-2002-CASTOR-DOS+KK-UASD-2014-CASTOR-DOS"),
    }
    for (crop, season), (months, source) in expect.items():
        r = L.resolve(crop, season=season, **RAJKOT)
        cal = r.block("calendar")
        assert cal["sow_months"] == months and cal["source"] == source, crop
        assert r.readiness == "L1", (crop, r.readiness_reason)     # nothing reviewed yet
    assert L.resolve("Wheat", season="rabi", **RAJKOT).block("calendar")["onset_anchor"] is False
    cumin = L.resolve("jeera", season="rabi", **RAJKOT)
    assert cumin.block("calendar")["season_days"] == [120, 122, 125]
    assert cumin.block_scope["calendar"] == "state:Gujarat"      # sow months from the state pack
    cotton = L.resolve("Cotton", season="kharif", **RAJKOT).block("harvest")
    assert (cotton["kind"], cotton["earliest_month_day"], cotton["latest_month_day"]) == \
        ("multi_pick", [10, 1], [12, 31])


def test_every_block_cites_a_registered_source():
    import csv
    from fi_knowledge import DATA_DIR
    with (DATA_DIR / "sources" / "registry.csv").open(encoding="utf-8", newline="") as f:
        known = {row["source_id"] for row in csv.DictReader(f)}
    missing = []
    for p in default_library().packs:
        for where, blocks in [("common", p.common), *p.seasons.items()]:
            for name in ("calendar", "stages", "curves", "harvest", "physiology", "grouping", "yield_prior"):
                blk = getattr(blocks, name)
                if blk is None:
                    continue
                for sid in blk.source.split("+"):
                    if sid not in known:
                        missing.append(f"{p.key}/{where}/{name}: {sid}")
            for rule in blocks.risk_rules or ():
                for sid in rule.source.split("+"):
                    if sid not in known:
                        missing.append(f"{p.key}/{where}/risk:{rule.id}: {sid}")
    from fi_core import risk
    for rule in risk.generic_rules():
        for sid in rule["source"].split("+"):
            if sid not in known:
                missing.append(f"generic/risk:{rule['id']}: {sid}")
    assert not missing, missing


def test_shipped_library_marathwada_cotton_uses_labelled_curve():
    r = default_library().resolve("Cotton", state="Maharashtra", district="Aurangabad", season="kharif")
    assert r.location.zone_id == "MH-marathwada"
    assert r.block("curves")["ndvi"]["curve_source"] == "labelled_mh2023"
    assert r.block("harvest")["kind"] == "multi_pick"
    assert r.block("calendar")["onset_rule"]["threshold_mm"] == 75.0
