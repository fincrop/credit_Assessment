"""WP1.11: Saurashtra crops on the credit side, via the Knowledge Library.

* Crop names normalise through the library's alias map (chickpea -> Gram,
  jeera -> Cumin, arandi -> Castor) when fi_core is installed.
* Cumin gets a CROP_DURATIONS row from its national pack (sourced 120-125 d);
  with no reference NDVI curve its peak is not tested against a generic default.
* Castor has no sourced duration yet, so the credit path still says it has
  nothing to check it against, rather than guessing.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fi_core.knowledge")

from config import CropGrowthCurves as C  # noqa: E402
from credit_assessment.analysis.crop_verification import (  # noqa: E402
    CONSISTENT, INCONSISTENT, INDETERMINATE, verify_declared_crop,
)


def test_aliases_from_the_library():
    assert C._normalize_crop_name("chickpea") == "Gram"
    assert C._normalize_crop_name("Chana") == "Gram"
    assert C._normalize_crop_name("jeera") == "Cumin"
    assert C._normalize_crop_name("arandi") == "Castor"
    assert C._normalize_crop_name("soybean") == "Soyabean"     # local table still first
    assert C._normalize_crop_name("Unknown") == "Unknown"      # unknown names pass through


def test_existing_rows_are_untouched_and_cumin_is_added_from_its_pack():
    assert C.CROP_DURATIONS["Gram"]["typical_days"] == 120
    cumin = C.CROP_DURATIONS["Cumin"]
    assert (cumin["min_days"], cumin["typical_days"], cumin["max_days"], cumin["season"]) == (120, 122, 125, "rabi")
    assert "KK-2016-CUMIN-PATAN" in cumin["description"]
    assert "Castor" not in C.CROP_DURATIONS
    assert "Cumin" not in C.EXPECTED_NDVI_CURVES                 # no invented curve


def test_cumin_declaration_checks_duration_and_skips_the_unknown_peak():
    ok = verify_declared_crop([{"duration_days": 118, "peak_ndvi": 0.48, "season_type": "rabi"}], "jeera")
    assert ok["canonical_crop"] == "Cumin" and ok["outcome"] == CONSISTENT
    assert ok["evidence"]["reference"]["expected_peak_ndvi"] is None
    bad = verify_declared_crop([{"duration_days": 230, "peak_ndvi": 0.8, "season_type": "rabi"}], "Cumin")
    assert bad["outcome"] == INCONSISTENT


def test_castor_is_named_but_not_judged():
    v = verify_declared_crop([{"duration_days": 180, "peak_ndvi": 0.7}], "castor")
    assert v["outcome"] == INDETERMINATE and v["canonical_crop"] is None
