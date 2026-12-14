"""Who may see which part of a village baseline (deferred fix D-2).

A village baseline mixes two kinds of content:

* village context from satellite and weather (cropland canopy vs the multi-year normal, monsoon
  onset, the drought panel, knowledge provenance). It describes the village, not anyone's
  farms, so every authorised caller sees it;
* the cohort of monitored parcels (how many, their sowing spread, stages, stress, active risk
  windows). That is built from clients' parcels, so a caller sees only the cohort of the
  parcels inside their own scope (organisation head: the organisation; field executive: the
  parcels they registered; Super Admin or the service key: all). The rule is the one parcels
  use (``request_scope.Scope.sees``).

The updater stores one small row per member parcel (``VillageBaseline.members``); the cohort
is rebuilt per request from the visible rows. The rows themselves never leave the API.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any, Iterable, Optional

RISK_NOTE = ("Risk windows: weather and crop stage that favour a pest or disease. "
             "They are not detections.")


def member_row(parcel, state, record: dict, windows: Optional[list] = None) -> dict:
    """The parcel's contribution to its village cohort, with the scope keys."""
    stress = (record.get("stress") or {}).get("latest_class") or "not_scored"
    active = sorted({str(w.get("agent")) for w in (windows or []) if w.get("active") and w.get("agent")})
    return {
        "parcel_id": parcel.parcel_id, "org_id": parcel.org_id, "registered_by": parcel.registered_by,
        "crop": str(record.get("crop") or parcel.declared_crop or "unknown"),
        "sowing": state.sowing_p50.isoformat() if getattr(state, "sowing_p50", None) else None,
        "stage": str(record.get("stage") or "unknown"), "stress": str(stress),
        "status": str(record.get("status") or "unknown"), "active_agents": active,
    }


def _quantiles(days: list[date]) -> dict:
    if not days:
        return {"p10": None, "p50": None, "p90": None}
    days = sorted(days)
    pick = lambda q: days[min(len(days) - 1, int(round(q * (len(days) - 1))))].isoformat()  # noqa: E731
    return {"p10": pick(0.1), "p50": pick(0.5), "p90": pick(0.9)}


def cohort_from_rows(rows: Iterable[dict]) -> tuple[dict, int, dict]:
    """(cohort per crop, parcel count, risk summary) from member rows."""
    rows = list(rows)
    by_crop: dict[str, list[dict]] = {}
    for r in rows:
        by_crop.setdefault(r.get("crop") or "unknown", []).append(r)
    cohort = {}
    for crop, rs in sorted(by_crop.items()):
        cohort[crop] = {
            "n": len(rs),
            "sowing": _quantiles([date.fromisoformat(r["sowing"]) for r in rs if r.get("sowing")]),
            "stages": dict(Counter(r.get("stage") or "unknown" for r in rs)),
            "stress": dict(Counter(r.get("stress") or "not_scored" for r in rs)),
            "status": dict(Counter(r.get("status") or "unknown" for r in rs)),
        }
    agents = Counter(a for r in rows for a in r.get("active_agents") or [])
    risk = {"note": RISK_NOTE, "fields_with_active": sum(1 for r in rows if r.get("active_agents")),
            "active_by_agent": dict(sorted(agents.items()))}
    return cohort, len(rows), risk


def scoped_baseline(baseline, scope, include: Optional[set] = None) -> dict[str, Any]:
    """The baseline as this caller may see it (JSON-ready). ``include`` limits the keys."""
    out = baseline.model_dump(mode="json")
    members = out.pop("members", None) or []
    if members:
        visible = [r for r in members if scope.sees(r.get("org_id"), r.get("registered_by"))]
        out["cohort"], out["parcel_count"], out["risk_summary"] = cohort_from_rows(visible)
        out["cohort_scope"] = "all" if not scope.restricted else "yours"
    elif scope.restricted:
        # Built before per-parcel rows were stored: the cohort may include other clients' parcels.
        out["cohort"], out["parcel_count"], out["risk_summary"] = {}, None, {}
        out["cohort_scope"] = "withheld"
        out["cohort_note"] = "Cohort withheld: this baseline predates organisation scoping; the next run rebuilds it."
    else:
        out["cohort_scope"] = "all"
    if include:
        out = {k: v for k, v in out.items() if k in include}
    return out
