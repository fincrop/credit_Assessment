"""
Crop Analysis Package (shared core)
===================================
Crop detection, cycle detection, field delineation and the land-cover gate,
shared by credit assessment, classification and monitoring, and farm monitoring.

The credit-only analysers (performance, land utilisation, crop verification)
live in ``credit_assessment.analysis``.
"""

from .crop_detector import CropDetector
from .crop_cycle_detector import CropCycleDetector, CropCycle

__all__ = [
    'CropDetector',
    'CropCycleDetector',
    'CropCycle',
]
