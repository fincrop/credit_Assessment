"""P2 / S11 (docs/deep-research-report-reviewed.md section 6.2): canopy moisture is counted once.

The vigour CVI is greenness only (NDVI, EVI), on the old CVI scale; canopy water (NDMI, carried
as LSWI) reaches the score only through the stability pillar's water-stress events.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]          # backend/
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import PipelineConfig  # noqa: E402
from credit_assessment.analysis.performance_analyzer import CropPerformanceAnalyzer  # noqa: E402


def _scene(day: str, ndvi: float, evi: float, ndmi: float) -> dict:
    return {"date": day, "indices": {"NDVI_mean": ndvi, "EVI_mean": evi, "NDMI_mean": ndmi,
                                     "LSWI_mean": ndmi, "NIRv_mean": ndvi * 0.3}}


def _season(ndmi_shift: float = 0.0) -> list[dict]:
    """A plain kharif crop: rise, peak, senescence; ten-day steps."""
    ndvi = [0.18, 0.22, 0.30, 0.42, 0.56, 0.68, 0.76, 0.78, 0.74, 0.65, 0.52, 0.38, 0.27]
    out = []
    for i, n in enumerate(ndvi):
        evi = 0.85 * n - 0.03
        ndmi = 0.75 * n - 0.15 + ndmi_shift
        out.append(_scene(f"2026-{6 + i // 3:02d}-{1 + 10 * (i % 3):02d}", n, evi, ndmi))
    return out


def test_cvi_is_greenness_on_the_old_scale():
    P = PipelineConfig
    assert P.CVI_VERSION == "cvi_green_v2"
    assert (P.CVI_NDVI_WEIGHT, P.CVI_EVI_WEIGHT) == (0.625, 0.375)          # old 0.5 : 0.3 balance
    cvi, ndvi, _ = CropPerformanceAnalyzer._extract_multi_index([_scene("2026-08-01", 0.7, 0.55, 0.3)])
    assert abs(cvi[0] - (P.CVI_OFFSET + P.CVI_SCALE * (0.625 * 0.7 + 0.375 * 0.55))) < 1e-9
    assert ndvi == [0.7]


def test_canopy_water_no_longer_moves_vigour():
    dry, wet = _season(ndmi_shift=-0.25), _season(ndmi_shift=+0.10)
    a = CropPerformanceAnalyzer(verbose=False)
    cvi_dry, _, _ = a._extract_multi_index(dry)
    cvi_wet, _, _ = a._extract_multi_index(wet)
    assert cvi_dry == cvi_wet                                              # NDMI is not in the CVI
    _, det_dry, _ = a._enhanced_health_score(dry, 150, False)
    _, det_wet, _ = a._enhanced_health_score(wet, 150, False)
    assert det_dry["biomass_score"] == det_wet["biomass_score"]
    assert det_dry["cvi_version"] == "cvi_green_v2"


def test_typical_season_scores_close_to_the_old_formula():
    """The calibration keeps scores in place: measured -1.7..+1.8 health points (p10..p90)."""
    class Old(CropPerformanceAnalyzer):
        @staticmethod
        def _extract_multi_index(sorted_scenes):
            c, n, d = [], [], []
            for s in sorted_scenes:
                x = s["indices"]
                c.append(max(0.0, 0.5 * x["NDVI_mean"] + 0.3 * x["EVI_mean"] + 0.2 * x["NDMI_mean"]))
                n.append(max(0.0, x["NDVI_mean"]))
                d.append(s["date"])
            return c, n, d

    season = _season()
    new_h, _, _ = CropPerformanceAnalyzer(verbose=False)._enhanced_health_score(season, 150, False)
    old_h, _, _ = Old(verbose=False)._enhanced_health_score(season, 150, False)
    assert abs(new_h - old_h) <= 3.0, (new_h, old_h)


def test_lswi_still_feeds_water_stress():
    nirv, lswi = CropPerformanceAnalyzer._extract_nirv_lswi(_season())
    assert len(lswi) == 13 and np.isfinite(lswi).all()


def test_report_methodology_names_the_vigour_method():
    from credit_assessment.report_payload import _cvi_version

    holding = {"performance_analysis": {"seasonal_performance": [{"health_detail": {"cvi_version": "cvi_green_v2"}}]}}
    per_plot = {"farm_assessments": [{"detail": {"performance_analysis": {"seasonal_performance": [
        {"yield_detail": {"cvi_version": "cvi_green_v2"}}]}}}]}
    assert _cvi_version(holding) == "cvi_green_v2"
    assert _cvi_version(per_plot) == "cvi_green_v2"
    assert _cvi_version({"performance_analysis": {"seasonal_performance": [{}]}}) is None   # older run: unknown
