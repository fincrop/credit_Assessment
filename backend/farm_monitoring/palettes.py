"""Index colour templates, sowing to harvest (docs/Index_Colour_Templates_Sowing_to_Harvest.docx).

One six-class ramp per index, the same ramp all season, so a colour always means the
same value and the season shows as colours moving up and back down. A value on a
class edge takes the higher class. Cloud-masked / no-data pixels inside the farm are
grey (#BDBDBD).

Each class is (lower edge, colour, class name, what the value says about the canopy or
surface); the first class has no lower edge. Meanings describe cover only, never a crop
stage: a low value can be a young crop, a thin patch or a harvested strip, and the
dashboard takes the stage from the crop calendar, not from the colour. Products the template does not name map onto it:
  * ``stress_class`` (the engine's per-pixel class) uses the Stress ramp;
  * ``anomaly`` (NDVI z-score against same-crop fields) uses the Stress colours on the
    engine's own z thresholds (-1 mild, -1.5 moderate, -2 severe).
"""
from __future__ import annotations

from typing import Optional

NO_DATA = "#BDBDBD"

Ramp = list[tuple[Optional[float], str, str, str]]

RAMPS: dict[str, dict] = {
    "ndvi": {"name": "NDVI", "units": "", "classes": [
        (None, "#7F5F35", "Bare / harvested", "Bare soil or crop residue"),
        (0.15, "#BF9A5C", "Very sparse", "Very little green cover"),
        (0.30, "#CFE585", "Sparse", "Thin green cover, soil shows through"),
        (0.45, "#A8D68C", "Moderate", "Partial green canopy"),
        (0.60, "#4FAE48", "Good", "Dense green canopy"),
        (0.75, "#1E7A34", "Peak", "Very dense, vigorous canopy"),
    ]},
    "ndre": {"name": "NDRE", "units": "", "classes": [
        (None, "#A63A2B", "Very low", "Bare soil or almost no chlorophyll"),
        (0.10, "#E07B39", "Low", "Little chlorophyll: young or nitrogen-short canopy"),
        (0.20, "#F2C94C", "Moderate", "Moderate chlorophyll"),
        (0.30, "#B5D95A", "Adequate", "Adequate chlorophyll"),
        (0.40, "#4FAE48", "Good", "Strong chlorophyll content"),
        (0.50, "#1E7A34", "High", "Very high chlorophyll, dense canopy"),
    ]},
    "ndmi": {"name": "NDMI", "units": "", "classes": [
        (None, "#8C5A2B", "Very dry", "Dry bare soil, severe water deficit"),
        (-0.20, "#D9B77A", "Dry", "Dry soil, early water stress"),
        (0.00, "#DCEBC0", "Low moisture", "Sparse crop or drying canopy"),
        (0.15, "#8FD0E0", "Adequate", "Normal canopy moisture"),
        (0.30, "#3C8DC4", "Good", "Well-watered full canopy"),
        (0.45, "#1B4F9C", "Very wet", "Saturated canopy or soil"),
    ]},
    "ndwi": {"name": "NDWI", "units": "", "classes": [
        (None, "#D8CBA0", "No surface water", "Dense canopy or dry soil"),
        (-0.40, "#BFE0D6", "Trace", "Sparse canopy, slightly damp"),
        (-0.20, "#7FCFD6", "Damp soil", "Recent rain or irrigation"),
        (0.00, "#36A8CF", "Wet soil", "Waterlogging risk"),
        (0.15, "#1E6FB5", "Flooded", "Flooded field, standing water"),
        (0.30, "#0B3A7A", "Open water", "Ponds, canals, deep flood"),
    ]},
    "vv": {"name": "Soil wetness (radar)", "units": "dB", "classes": [
        (None, "#0F1B3D", "Very low", "Standing water or smooth bare soil"),
        (-18.0, "#2B4C8C", "Low", "Sparse cover or dry soil"),
        (-15.0, "#3F8FB5", "Medium-low", "Moderate cover"),
        (-12.0, "#6CC3A0", "Medium", "Full cover or moist soil"),
        (-9.0, "#D9E36B", "High", "Dense cover or wet soil"),
        (-6.0, "#F6B73C", "Very high", "Very rough, wet or built-up surface"),
    ]},
    "vh": {"name": "Biomass (radar)", "units": "dB", "classes": [
        (None, "#2A0A3D", "Very low", "Bare or flooded soil"),
        (-26.0, "#5B1A6B", "Low", "Little crop mass"),
        (-23.0, "#9B2C7E", "Medium-low", "Light crop mass"),
        (-20.0, "#D9507A", "Medium", "Moderate crop mass"),
        (-17.0, "#F28C5E", "High", "High crop mass"),
        (-14.0, "#FCD58A", "Very high", "Very dense or lodged crop"),
    ]},
    # NDVI z-score against same-crop fields at the same crop age, on the Stress colours.
    "anomaly": {"name": "Anomaly", "units": "z", "classes": [
        (None, "#7A1414", "Severe", "Far below similar fields: crop damage or failure likely"),
        (-2.5, "#D8402B", "High", "Well below similar fields: field visit needed"),
        (-2.0, "#F29A2E", "Moderate", "Below similar fields: yield-affecting stress likely"),
        (-1.5, "#F2D43D", "Mild", "Early stress: check water and nutrients"),
        (-1.0, "#9CCB4B", "Low", "Slightly below similar fields: watch"),
        (-0.5, "#2E9B4A", "None", "In line with or above similar fields"),
    ]},
}

# The engine's per-pixel stress classes (1 healthy .. 4 severe, 5 establishing) on the Stress ramp.
CLASS_PRODUCTS: dict[str, dict] = {
    "stress_class": {"name": "Crop stress", "classes": [
        (1, "#1E7A34", "No stress", "Growing as expected for its age"),
        (2, "#C9DE55", "Mild stress", "Slightly behind: check water and nutrients"),
        (3, "#F29A2E", "Moderate stress", "Clearly behind: yield-affecting stress likely"),
        (4, "#C62F22", "High stress", "Far behind: field visit needed"),
        (5, "#8FB8D9", "Young crop", "Establishing: low canopy is expected, not stress"),
    ]},
    "stage": {"name": "Crop stage", "classes": [
        (1, "#7F5F35", "Pre-sowing", "Before sowing"),
        (2, "#BF9A5C", "Emergence", "Emergence and establishment"),
        (3, "#4FAE48", "Vegetative", "Vegetative growth"),
        (4, "#1E7A34", "Reproductive", "Flowering and fruit / grain fill"),
        (5, "#CFE585", "Maturity", "Maturity"),
        (6, "#8C5A2B", "Harvested", "Harvested"),
    ]},
}


def is_class_product(product: str) -> bool:
    return product in CLASS_PRODUCTS


def legend(product: str) -> Optional[dict]:
    """The legend the dashboard draws: classes with their range, colour and field meaning."""
    if product in CLASS_PRODUCTS:
        spec = CLASS_PRODUCTS[product]
        return {"name": spec["name"], "kind": "classes",
                "classes": [{"value": v, "color": c, "label": n, "meaning": m} for v, c, n, m in spec["classes"]],
                "no_data": NO_DATA}
    spec = RAMPS.get(product)
    if spec is None:
        return None
    cls = spec["classes"]
    rows = []
    for i, (lo, color, name, meaning) in enumerate(cls):
        hi = cls[i + 1][0] if i + 1 < len(cls) else None
        rows.append({"min": lo, "max": hi, "color": color, "label": name, "meaning": meaning})
    return {"name": spec["name"], "kind": "ramp", "units": spec["units"], "classes": rows, "no_data": NO_DATA}


def classify(product: str, value: Optional[float]) -> Optional[dict]:
    """The class of one value (edges go to the higher class)."""
    if value is None:
        return None
    lg = legend(product)
    if lg is None:
        return None
    if lg["kind"] == "classes":
        return next((c for c in lg["classes"] if c["value"] == int(round(value))), None)
    out = lg["classes"][0]
    for c in lg["classes"]:
        if c["min"] is None or value >= c["min"]:
            out = c
    return out
