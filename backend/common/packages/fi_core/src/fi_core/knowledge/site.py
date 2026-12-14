"""Place knowledge that is not about one crop (fi_knowledge/data/site/).

The village soil-water bucket runs once per village, so its parameters are keyed by
place: zone -> state -> default, most specific first. Every answer says which entry
answered and carries its source and status, like crop knowledge does.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

import yaml
from pydantic import BaseModel, Field

from fi_core.knowledge.schema import Status


class WaterBalance(BaseModel):
    source: str = Field(min_length=1)
    status: Status
    awc_mm: float = Field(gt=0, le=600)
    kc: float = Field(gt=0, le=2.0)
    note: Optional[str] = None


class _Override(WaterBalance):
    level: str = Field(pattern="^(state|zone)$")
    scope_id: str = Field(min_length=1)


@lru_cache(maxsize=1)
def _water_balance_table() -> tuple[WaterBalance, tuple[_Override, ...]]:
    from fi_knowledge import DATA_DIR

    raw = yaml.safe_load((DATA_DIR / "site" / "water_balance.yaml").read_text(encoding="utf-8")) or {}
    default = WaterBalance.model_validate(raw["default"])
    overrides = tuple(_Override.model_validate(o) for o in (raw.get("overrides") or []))
    return default, overrides


def water_balance(state: Optional[str] = None, zone_id: Optional[str] = None) -> dict:
    """Bucket parameters for a place: {awc_mm, kc, source, status, scope, note}."""
    default, overrides = _water_balance_table()
    norm = lambda s: str(s or "").strip().lower()  # noqa: E731
    for level, key in (("zone", zone_id), ("state", state)):
        if not key:
            continue
        for o in overrides:
            if o.level == level and norm(o.scope_id) == norm(key):
                return {**o.model_dump(mode="json", exclude={"level", "scope_id"}), "scope": f"{level}:{o.scope_id}"}
    return {**default.model_dump(mode="json"), "scope": "default"}
