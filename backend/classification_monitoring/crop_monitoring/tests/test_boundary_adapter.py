"""S18 engine adapter: every field of a synthetic village gets a boundary check record."""
from __future__ import annotations

import pytest

pytest.importorskip("fi_core.boundary")

from src.raster import engine  # noqa: E402

STATUSES = {"consistent", "mixed_sowing", "foreign_area", "extends_beyond", "displaced", "mismatch",
            "too_early", "insufficient_data", "not_assessed"}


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


def test_every_field_gets_a_check_and_plain_runs_are_unchanged(built):
    req, inputs = built
    base = engine.VillageRequest(**{**req.__dict__, "out_dir": None, "curves": None})
    plain = engine.run(base, inputs, progress=lambda m: None)
    checked = engine.run(engine.VillageRequest(**{**base.__dict__, "boundary_check": True}), inputs,
                         progress=lambda m: None)
    assert all("boundary_check" not in r for r in plain["records"])
    seen = set()
    for r in checked["records"]:
        bc = r["boundary_check"]
        assert bc["status"] in STATUSES, bc
        seen.add(bc["status"])
        if bc.get("suggested_geometry"):
            assert bc["suggested_geometry"]["type"] in ("Polygon", "MultiPolygon")
        for f in (bc.get("groups") or {}).get("features", []):
            assert f["properties"]["group"] in ("main", "second_sowing", "other_crop", "non_crop")
    assert seen, "no field was checked"
    # The synthetic village draws every line correctly: a field's own edge band (pixels the line
    # crosses) must never read as "the crop continues outside" (regression, P7).
    assert seen <= {"consistent", "mismatch"}, seen
    strip = lambda rs: [{k: v for k, v in r.items() if k != "boundary_check"} for r in rs]  # noqa: E731
    assert strip(checked["records"]) == strip(plain["records"])        # the check never changes other outputs
