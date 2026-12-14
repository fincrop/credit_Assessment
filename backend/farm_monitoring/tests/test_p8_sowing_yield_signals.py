"""P8: sowing evidence (S9) and the radiation-use yield line (S7) reach the parcel state and the signals."""
from __future__ import annotations

from datetime import date

from fi_platform.storage import Parcel
from farm_monitoring import signals
from farm_monitoring.state_updater import state_from_record

GEOM = {"type": "Polygon", "coordinates": [[[70.80, 22.30], [70.801, 22.30], [70.801, 22.301], [70.80, 22.301],
                                            [70.80, 22.30]]]}

EVIDENCE = {
    "onset": {"date": "2026-06-20", "note": "x"}, "regime": "rainfed",
    "cues": [{"family": "optical_fit", "sowing": "2026-06-25", "sigma_days": 7.0, "used": True, "detail": ""},
             {"family": "radar", "sowing": "2026-06-28", "sigma_days": 9.6, "used": True, "detail": ""}],
    "satellite_only": {"status": "estimated", "date": "2026-06-26", "p10": "2026-06-20", "p90": "2026-07-02"},
    "radar": {"looks": 21, "median_revisit_days": 6.0, "emergence": "2026-07-28", "previous_look": "2026-07-16",
              "gap_days": 12, "lag_days": 30,
              "tracks": [{"track": "DESCENDING 63", "looks": 9, "emergence": None},
                         {"track": "DESCENDING 136", "looks": 12, "emergence": "2026-07-28"}]},
}
RUE = {"basis": "radiation_use", "yield_t_ha": 0.62, "yield_p10": 0.35, "yield_p90": 0.89, "product": "lint",
       "observed_season_share": 0.7, "label": "Radiation-use estimate"}


def _rec():
    return {"crop": "Cotton", "status": "confirmed", "sowing": {"status": "provided", "date": "2026-06-26",
                                                                 "p10": "2026-06-24", "p90": "2026-06-28"},
            "sowing_evidence": EVIDENCE, "das": 120, "stage": "boll_development",
            "yield": {"basis": "reference_curve", "yield_index": 0.97, "yield_t_ha": None, "radiation_use": RUE,
                      "label": "Relative"}}


def test_state_keeps_sowing_evidence_and_radiation_use_line():
    p = Parcel(parcel_id="pcl_p8", tenant="t1", geometry=GEOM, declared_crop="Cotton",
               declared_sowing=date(2026, 6, 26), pixel_class="field_scalar")
    st = state_from_record(p, _rec(), season="kharif", year=2026, as_of=date(2026, 10, 24), run_id="r1", document={})
    assert st.sowing_model["evidence"]["radar"]["tracks"][1]["track"] == "DESCENDING 136"
    assert st.yield_estimate["radiation_use"]["product"] == "lint"

    sigs = {s["indicator"]: s for s in signals.signals_for(p, st, [])}
    cues = sigs["sowing_date"]["cues"]
    assert [c["family"] for c in cues] == ["optical_fit", "radar", "radar_looks"]
    assert cues[-1]["tracks"] == [{"track": "DESCENDING 63", "looks": 9}, {"track": "DESCENDING 136", "looks": 12}]
    ru = sigs["yield_attainable_radiation_use"]
    assert ru["category"] == "potential"
    assert ru["value"] == 0.62 and ru["unit"] == "t/ha" and ru["product"] == "lint"
    assert ru["status"] == "forecast" and ru["evidence"] == "satellite+weather"


def test_small_plot_gets_no_radiation_use_line():
    p = Parcel(parcel_id="pcl_small", tenant="t1", geometry=GEOM, declared_crop="Cotton",
               declared_sowing=date(2026, 6, 26), pixel_class="village_context")
    st = state_from_record(p, _rec(), season="kharif", year=2026, as_of=date(2026, 10, 24), run_id="r1", document={})
    assert st.yield_estimate["basis"] == "village_context" and "radiation_use" not in st.yield_estimate
    assert "yield_attainable_radiation_use" not in {s["indicator"] for s in signals.signals_for(p, st, [])}
