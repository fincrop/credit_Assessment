"""Crop name normalisation: every spelling a customer or survey uses -> one key.

Canonical keys match the names the existing science code uses
(``CropGrowthCurves`` / ``library.PRIORS``), so "Soyabean" and "Gram" stay as
they are and "soybean" / "chickpea" map onto them.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import yaml


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.casefold())


class Aliases:
    def __init__(self, canonical_to_aliases: dict[str, list[str]]):
        self.canonical = tuple(sorted(canonical_to_aliases))
        self._map: dict[str, str] = {}
        for canon, names in canonical_to_aliases.items():
            for n in [canon, *(names or [])]:
                key = _norm(str(n))
                prev = self._map.get(key)
                if prev is not None and prev != canon:
                    raise ValueError(f"alias {n!r} maps to both {prev!r} and {canon!r}")
                self._map[key] = canon

    @classmethod
    def load(cls, path: Path) -> "Aliases":
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return cls(data)

    def canonical_name(self, name: Optional[str]) -> Optional[str]:
        """Canonical key, or None for an empty or unknown name."""
        if not name or not str(name).strip():
            return None
        return self._map.get(_norm(str(name)))
