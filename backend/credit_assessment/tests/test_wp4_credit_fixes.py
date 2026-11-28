"""WP4: polygon footprint for satellite reductions (D1) and the two dead gate penalties (D2, D3)."""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from shapely.geometry import GeometryCollection, LineString, Polygon, box, shape

from utils.parcel_viability import MARGINAL, VIABLE
from credit_assessment.assessment.risk_index_engine import RiskIndexEngine
from config import PipelineConfig
from crop_analysis.land_cover_gate import FLAG, PASS
from data_acquisition import satellite_collector as sc
from data_acquisition.footprint import reduction_footprint
from test_credit_scoring_golden import _fixture_assessment

# An L-shaped 0.6 ha Saurashtra-sized plot near Rajkot: its bounding box is ~2x its area.
DEG = 1 / 111_320.0                                          # ~1 m in degrees of latitude
X0, Y0 = 70.80, 22.30


def _plot(w_m, h_m, x0=X0, y0=Y0):
    return box(x0, y0, x0 + w_m * DEG, y0 + h_m * DEG)


L_SHAPE = _plot(110, 40).union(_plot(40, 110))


def _area_m2(geojson_or_geom):
    from pyproj import Geod

    g = shape(geojson_or_geom) if isinstance(geojson_or_geom, dict) else geojson_or_geom
    return abs(Geod(ellps="WGS84").geometry_area_perimeter(g)[0])


# ------------------------------------------------------------------ D1 footprint
def test_footprint_is_the_inset_polygon_not_the_box():
    fp, info = reduction_footprint(L_SHAPE, inset_m=5.0, min_pixels=8)
    g = shape(fp)
    assert info["method"] == "polygon_inset" and info["inset_m"] == 5.0 and info["utm_epsg"] == 32642
    assert L_SHAPE.buffer(1e-9).contains(g)                       # never outside the parcel
    bbox_m2 = _area_m2(box(*L_SHAPE.bounds))
    assert _area_m2(g) < 0.5 * bbox_m2                            # the box was ~2x the real field
    assert 0.6 * _area_m2(L_SHAPE) < _area_m2(g) < _area_m2(L_SHAPE)


def test_tiny_plot_keeps_its_polygon_without_inset():
    fp, info = reduction_footprint(_plot(25, 25), inset_m=5.0, min_pixels=8)   # ~6 pixels
    assert info["method"] == "polygon_too_small_for_inset" and info["inset_m"] == 0.0
    assert abs(_area_m2(shape(fp)) - _area_m2(_plot(25, 25))) < 1.0


def test_repaired_geometry_collections_keep_only_polygons():
    gc = GeometryCollection([_plot(60, 60), LineString([(X0, Y0), (X0 + 0.01, Y0 + 0.01)])])
    fp, info = reduction_footprint(gc)
    assert fp["type"] == "Polygon" and info["method"] == "polygon_inset"
    assert reduction_footprint(GeometryCollection([LineString([(0, 0), (1, 1)])]))[0] is None


def test_footprint_is_plain_json_and_picks_the_local_utm_zone():
    fp, info = reduction_footprint(_plot(80, 80, x0=-47.9, y0=-15.8))      # southern hemisphere
    assert info["utm_epsg"] == 32723
    assert isinstance(fp["coordinates"], list) and isinstance(fp["coordinates"][0][0], list)


class _FakeGeometry:
    def __init__(self, geojson, proj=None, geodesic=None):
        self.kind, self.geojson = "polygon", geojson

    @staticmethod
    def Rectangle(bbox, proj=None, geodesic=None):
        return SimpleNamespace(kind="bbox", bbox=bbox)


def test_gee_reduces_over_the_polygon_and_points_keep_the_box(monkeypatch):
    monkeypatch.setattr(sc, "ee", SimpleNamespace(Geometry=_FakeGeometry))
    fp, _ = reduction_footprint(L_SHAPE)
    assert sc.SatelliteDataCollector._reduction_aoi(list(L_SHAPE.bounds), fp).kind == "polygon"
    assert sc.SatelliteDataCollector._reduction_aoi(list(L_SHAPE.bounds), None).kind == "bbox"


def _collector(monkeypatch):
    col = sc.SatelliteDataCollector.__new__(sc.SatelliteDataCollector)
    col.use_gee, col.gee_ready, col.verbose = True, True, False
    seen = {}

    def fake_gee(**kw):
        seen.update(kw)
        return {"mode": "continuous"}

    monkeypatch.setattr(col, "_collect_continuous_gee", fake_gee)
    return col, seen


def test_collector_passes_the_polygon_footprint_to_gee(monkeypatch):
    col, seen = _collector(monkeypatch)
    out = col.collect_historical_data(geometry=L_SHAPE.__geo_interface__, field_area_ha=0.6)
    assert seen["footprint"]["type"] == "Polygon"
    assert out["geospatial_prep"]["reduction_footprint"]["method"] == "polygon_inset"


def test_point_inputs_still_use_the_buffered_box(monkeypatch):
    col, seen = _collector(monkeypatch)
    out = col.collect_historical_data(latitude=Y0, longitude=X0, field_area_ha=0.6)
    assert seen["footprint"] is None
    assert out["geospatial_prep"]["reduction_footprint"] == {"method": "bbox", "reason": "point"}


def test_cache_key_changes_with_the_reduction_method(monkeypatch):
    from credit_assessment.main import SatelliteBasedCreditPipeline as P

    args = ("f1", Y0, X0, 0.6, None, 10, "2024-06-15", "2026-11-01")
    k1 = P._build_satellite_cache_key(*args)
    monkeypatch.setattr(PipelineConfig, "FOOTPRINT_INSET_M", 0.0)
    assert P._build_satellite_cache_key(*args) != k1


# ------------------------------------------------------------------ D2 / D3 gate penalties
def _score(**extra):
    a = _fixture_assessment()
    a.update(copy.deepcopy(extra))
    return RiskIndexEngine(verbose=False).score(a)


def test_clean_parcel_is_unchanged():
    base = _score()
    clean = _score(parcel_viability={"outcome": VIABLE}, land_cover={"outcome": PASS})
    assert clean["index_score"] == base["index_score"] and clean["confidence_gate"] == base["confidence_gate"]
    assert clean["gate_penalties"]["factors"] == {} and clean["gate_penalties"]["applied"] == 1.0


def test_marginal_parcel_is_discounted(capsys):
    base, out = _score(), _score(parcel_viability={"outcome": MARGINAL})
    assert PipelineConfig.PARCEL_MARGINAL_GATE_PENALTY == 0.92      # owner decision, 26 Nov 2026
    assert out["confidence_gate"] == round(base["confidence_gate"] * 0.92, 3)
    assert out["gate_penalties"]["factors"] == {"parcel_marginal": 0.92}
    assert "PARCEL_MARGINAL" in {c["code"] for c in out["reason_codes"]}
    assert out["index_score"] < base["index_score"]


def test_flagged_land_cover_is_discounted():
    base, out = _score(), _score(land_cover={"outcome": FLAG})
    assert PipelineConfig.LANDCOVER_FLAG_GATE_PENALTY == 0.85
    assert out["confidence_gate"] == round(base["confidence_gate"] * 0.85, 3)
    assert "LANDCOVER_FLAGGED" in {c["code"] for c in out["reason_codes"]}


def test_stacked_doubts_never_cut_more_than_the_floor():
    base = _score()
    out = _score(parcel_viability={"outcome": MARGINAL}, land_cover={"outcome": FLAG},
                 geospatial_prep={"geometry_source": "polygon_rejected_fallback_point"})
    assert set(out["gate_penalties"]["factors"]) == {"geometry_substituted", "parcel_marginal",
                                                     "land_cover_flagged"}
    assert out["gate_penalties"]["applied"] == PipelineConfig.GATE_PENALTY_FLOOR == 0.70   # not 0.665
    assert out["confidence_gate"] == round(base["confidence_gate"] * 0.70, 3)


def test_substituted_footprint_alone_behaves_as_before():
    base = _score()
    out = _score(geospatial_prep={"geometry_source": "point"})
    assert out["confidence_gate"] == round(base["confidence_gate"] * 0.85, 3)


@pytest.mark.parametrize("bad", [None, "marginal", {}, {"outcome": None}])
def test_missing_or_odd_verdicts_never_penalise(bad):
    assert _score(parcel_viability=bad, land_cover=bad)["gate_penalties"]["applied"] == 1.0


# ------------------------------------------------------------------ GEE only (STAC disabled 26 Nov 2026)
def test_stac_provider_is_refused(monkeypatch):
    monkeypatch.setenv("SATELLITE_PROVIDER", "stac")
    with pytest.raises(ValueError, match="only satellite provider"):
        sc.SatelliteDataCollector(verbose=False)


def test_failed_earth_engine_start_raises_instead_of_falling_back(monkeypatch):
    monkeypatch.delenv("SATELLITE_PROVIDER", raising=False)
    monkeypatch.setattr(sc.SatelliteDataCollector, "_initialize_gee", lambda self: False)
    with pytest.raises(RuntimeError, match="Earth Engine"):
        sc.SatelliteDataCollector(verbose=False)


def test_collector_never_reaches_stac(monkeypatch):
    col, _ = _collector(monkeypatch)
    col.gee_ready = False
    with pytest.raises(RuntimeError, match="STAC fallback is disabled"):
        col.collect_historical_data(latitude=Y0, longitude=X0, field_area_ha=0.6)
