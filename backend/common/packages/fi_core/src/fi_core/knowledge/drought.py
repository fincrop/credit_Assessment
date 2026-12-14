"""Village drought indicator thresholds (fi_knowledge/data/drought/indicators.yaml).

Each indicator keeps its own status (normal / watch / alert); there is no composite
drought score (docs/deep-research-report-reviewed.md section 10.3, S13).
"""
from __future__ import annotations

from functools import lru_cache
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field

from fi_core.knowledge.schema import Status


class Indicator(BaseModel):
    label: str
    unit: str
    direction: Literal["below", "above"]
    watch: float
    alert: float
    source: str = Field(min_length=1)
    status: Status
    note: Optional[str] = None


@lru_cache(maxsize=1)
def drought_indicators() -> dict[str, Indicator]:
    from fi_knowledge import DATA_DIR

    raw = yaml.safe_load((DATA_DIR / "drought" / "indicators.yaml").read_text(encoding="utf-8")) or {}
    return {k: Indicator.model_validate(v) for k, v in (raw.get("indicators") or {}).items()}


def classify(key: str, value: Optional[float]) -> str:
    """normal / watch / alert for one indicator value; "unavailable" when there is no value."""
    if value is None:
        return "unavailable"
    ind = drought_indicators()[key]
    if ind.direction == "below":
        return "alert" if value <= ind.alert else "watch" if value <= ind.watch else "normal"
    return "alert" if value >= ind.alert else "watch" if value >= ind.watch else "normal"
