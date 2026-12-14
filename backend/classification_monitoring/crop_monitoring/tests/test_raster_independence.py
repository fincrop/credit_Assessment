"""P1 (docs/deep-research-report-reviewed.md section 6.5, step 1): the raster engine no longer
depends on the point engine, and what moved behaves exactly as before.

* The raster package imports nothing from the point-engine modules.
* knowledge.fallback_stage gives the same stage as the point engine's library tables for
  every crop and tau (frozen to tests/golden/legacy_library_priors.json when the point engine
  was retired in P4).
* The point-engine modules are gone.
"""
from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path

import pytest

from src.raster import knowledge as kn

RASTER = Path(__file__).resolve().parents[1] / "src" / "raster"
POINT_ENGINE = {"observe", "models", "weather", "library", "pipeline", "zones", "state", "stress", "sowing",
                "progress", "nitrogen", "yield_model", "layers", "synthetic"}

# A frozen sample of the old library.stage_name(get_prior(crop), tau) answers.
FROZEN = {
    ("Cotton", 0.05): "emergence", ("Cotton", 0.40): "flowering", ("Cotton", 0.60): "boll",
    ("Wheat", 0.30): "tillering", ("Wheat", 0.70): "grain fill", ("Maize", 0.50): "reproductive",
    ("Gram", 0.70): "pod fill", ("Potato", 0.50): "bulking", ("Sugarcane", 0.50): "grand growth",
    ("Cumin", 0.50): "reproductive", ("Unknown", 0.95): "maturity", ("Cotton", 0.0): "pre-emergence",
    ("Cotton", 1.5): "maturity",
}


def test_raster_package_imports_nothing_from_the_point_engine():
    for path in RASTER.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("src."):
                top = node.module.split(".")[1]
                assert top not in POINT_ENGINE, f"{path.name} imports src.{top}"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    assert not (parts[0] == "src" and len(parts) > 1 and parts[1] in POINT_ENGINE), \
                        f"{path.name} imports {alias.name}"


@pytest.mark.parametrize("key,stage", sorted(FROZEN.items()))
def test_fallback_stage_frozen(key, stage):
    crop, tau = key
    assert kn.fallback_stage(crop, tau) == stage


def test_fallback_stage_matches_the_point_engine_tables():
    frozen = json.loads((Path(__file__).parent / "golden" / "legacy_library_priors.json").read_text(encoding="utf-8"))
    for crop, names in frozen["stage_names"].items():
        for tau, name in zip(frozen["taus"], names):
            assert kn.fallback_stage(crop, tau) == name, (crop, tau)


def test_point_engine_is_retired():
    for mod in sorted(POINT_ENGINE):
        assert importlib.util.find_spec(f"src.{mod}") is None, f"src/{mod}.py still exists"
