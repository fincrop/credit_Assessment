"""Knowledge Library data: crop x zone x season packs, zones, aliases, sources.

Data only. Code that reads it lives in ``fi_core.knowledge``; science modules
never open these files themselves.
"""
from __future__ import annotations

from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
