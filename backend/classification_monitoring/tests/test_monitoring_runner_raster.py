"""Monitoring runner helpers for the raster engine."""
from __future__ import annotations

from classification_monitoring import monitoring_runner as mr


def test_engine_defaults_to_raster(monkeypatch):
    monkeypatch.delenv("MONITORING_ENGINE", raising=False)
    assert mr._engine() == "raster"
    monkeypatch.setenv("MONITORING_ENGINE", "point")
    assert mr._engine() == "point"


def test_large_documents_drop_intervals_and_say_so(monkeypatch):
    monkeypatch.setattr(mr, "MAX_RESULT_BYTES", 2_000)
    doc = {"zones": [{"zone_id": f"{i}-z1", "intervals": [{"date": "2026-09-01", "x": "y" * 50}] * 5}
                     for i in range(20)]}
    out = mr._fit_document(doc)
    assert all("intervals" not in z for z in out["zones"])
    assert "local monitoring file" in out["trimmed"]["reason"]


def test_small_documents_are_untouched():
    doc = {"zones": [{"zone_id": "1-z1", "intervals": [{"date": "2026-09-01"}]}]}
    assert mr._fit_document(doc) is doc and "trimmed" not in doc


def _yields_table(tmp_path, monkeypatch):
    table = tmp_path / "district_yields.csv"
    table.write_text("state,district,crop,year,yield_t_ha,source,note\n"
                     "Maharashtra,Beed,Cotton,2023,1.04,official,\n"
                     "Karnataka,Bidar,Cotton,2023,0.90,official,\n", encoding="utf-8")
    monkeypatch.setenv("DISTRICT_YIELDS_PATH", str(table))


def test_typed_district_yield_is_used_only_for_a_single_crop_without_a_table(monkeypatch, tmp_path):
    monkeypatch.setenv("DISTRICT_YIELDS_PATH", str(tmp_path / "missing.csv"))
    rows = mr._district_rows({"district_yield_t_ha": "1.4"}, ["Cotton"])
    assert rows == [{"crop": "Cotton", "year": 0, "yield_t_ha": 1.4,
                     "source": "entered on the monitoring request"}]
    assert mr._district_rows({"district_yield_t_ha": "1.4"}, ["Cotton", "Soyabean"]) == []


def test_a_job_without_a_district_never_takes_table_rows(monkeypatch, tmp_path):
    _yields_table(tmp_path, monkeypatch)
    rows = mr._district_rows({"district_yield_t_ha": "1.4"}, ["Cotton"])
    assert rows == [{"crop": "Cotton", "year": 0, "yield_t_ha": 1.4,
                     "source": "entered on the monitoring request"}]
    assert mr._district_rows({}, ["Cotton"]) == []


def test_table_rows_match_district_and_state(monkeypatch, tmp_path):
    _yields_table(tmp_path, monkeypatch)
    rows = mr._district_rows({"district": "beed"}, ["Cotton"])
    assert [r["yield_t_ha"] for r in rows] == [1.04]
    assert mr._district_rows({"district": "Beed", "state": "Karnataka"}, ["Cotton"]) == []
    assert mr._district_rows({"district": "Bidar", "state": "Karnataka"}, ["Cotton"])[0]["yield_t_ha"] == 0.90


def test_jsonable_turns_dates_into_strings():
    from datetime import date, datetime
    out = mr._jsonable({"d": date(2026, 6, 20), "t": datetime(2026, 6, 20, 5), "l": [date(2026, 7, 1)]})
    assert out["d"] == "2026-06-20" and out["l"] == ["2026-07-01"]
    assert isinstance(out["t"], datetime)


# ---------------------------------------------------------------- knowledge location (any place, no config)
def test_mapped_district_resolves_to_its_zone():
    zone, loc, how = mr._knowledge_zone({"state": "Gujarat", "district": "Rajkot"})
    assert (zone, how) == ("GJ-north-saurashtra", "district")
    assert loc == {"state": "Gujarat", "district": "Rajkot"}


def test_district_aliases_and_case_are_matched():
    assert mr._knowledge_zone({"state": "maharashtra", "district": "aurangabad"})[0] == "MH-marathwada"


def test_explicit_zone_id_wins_over_location():
    zone, _, how = mr._knowledge_zone({"zone_id": "GJ-north-saurashtra", "state": "Maharashtra", "district": "Beed"})
    assert (zone, how) == ("GJ-north-saurashtra", "zone_id")


def test_unmapped_place_gets_national_knowledge_never_another_region():
    zone, loc, how = mr._knowledge_zone({"state": "Karnataka", "district": "Bidar"})
    assert zone is None and loc == {"state": "Karnataka", "district": "Bidar"} and how == "national:no_local_pack"
    zone, loc, how = mr._knowledge_zone({"state": "Gujarat", "district": "Somewhere-new"})
    assert zone is None and how == "state:no_local_pack"            # Gujarat state packs still apply
    assert mr._knowledge_zone({}) == (mr.NATIONAL_KNOWLEDGE, {}, "national:no_location")
    zone, _, how = mr._knowledge_zone({"zone_id": "XX-nowhere", "state": "Karnataka", "district": "Bidar"})
    assert zone is None and how == "national:no_local_pack"          # unknown zone ignored, location used


def _captured_request(monkeypatch, tmp_path, inputs):
    mr._monitoring_package()
    from src.raster import engine

    seen = {}

    class Stop(Exception):
        pass

    def fake_request(**kw):
        seen.update(kw)
        raise Stop

    monkeypatch.setattr(engine, "VillageRequest", fake_request)
    monkeypatch.setenv("MONITORING_RASTER_ROOT", str(tmp_path))
    fields = [{"field_id": "p1", "crop": "Cotton", "geometry": {}}]
    try:
        mr._score_raster(None, "job1", {**inputs, "as_of": "2027-08-01"}, fields)
    except Stop:
        pass
    return seen


def test_raster_job_passes_zone_and_location_to_the_engine(monkeypatch, tmp_path):
    seen = _captured_request(monkeypatch, tmp_path, {"state": "Gujarat", "district": "Rajkot"})
    assert seen["zone_id"] == "GJ-north-saurashtra"
    assert seen["location"] == {"state": "Gujarat", "district": "Rajkot"}
    assert seen["lineage"]["knowledge_zone_source"] == "district"
    seen = _captured_request(monkeypatch, tmp_path, {"state": "Odisha", "district": "Cuttack"})
    assert seen["zone_id"] is None and seen["location"]["state"] == "Odisha"


def test_raster_job_without_location_runs_on_national_knowledge(monkeypatch, tmp_path):
    from src.raster import knowledge as kn

    seen = _captured_request(monkeypatch, tmp_path, {})
    assert seen["zone_id"] == mr.NATIONAL_KNOWLEDGE == kn.NATIONAL
