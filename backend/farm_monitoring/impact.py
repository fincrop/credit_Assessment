"""Weather exposure -> observed impact (S16, docs/deep-research-report-reviewed.md section 10.3).

A heat, cold, dry-spell or heavy-rain window is *exposure*: the weather happened at a sensitive
stage. Whether the crop then fell behind is a separate question, answered only from the farm's
own satellite looks against comparable fields (cohort z-scores) in the weeks after the window:

    yes            a scored look after the window start fell below similar fields
    no             scored looks exist after the window and none fell below similar fields
    not_seen_yet   no scored look yet, and the follow-up period is still open
    not_seen       the follow-up period closed without a clear look
    pending        the window rests on forecast days that have not happened yet
    not_assessed   the plot is too small for its own health score (village context)

It never names a cause: the canopy may have fallen behind for another reason. Pest and disease
windows are not checked this way, so nothing here reads as a pest detection.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

EXPOSURE_TYPES = ("heat_stress_window", "cold_stress_window", "heat", "dry_spell", "heavy_rain")
RISK_TYPES = ("pest_risk_window", "disease_risk_window")
FOLLOW_UP_DAYS = 21
BEHIND = ("mild", "moderate", "severe")
SCORED = BEHIND + ("healthy",)
NOTE = ("Exposure and impact are reported separately. 'yes' means the canopy fell behind similar fields after "
        "this weather; the cause is not confirmed.")


def _d(v) -> Optional[date]:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def impact_of(alert_type: str, starts: date, ends: date, looks: list[dict], as_of: date, *,
              village_context: bool = False, forecast: bool = False) -> Optional[dict]:
    """The impact record for one exposure window, or None for other alert types."""
    if alert_type not in EXPOSURE_TYPES:
        return None
    base = {"window_end": ends.isoformat(), "follow_up_days": FOLLOW_UP_DAYS, "note": NOTE}
    if village_context:
        return {**base, "impact_observed": "not_assessed",
                "reason": "Plot too small for its own health score; see the village context."}
    if forecast and ends > as_of:
        return {**base, "impact_observed": "pending", "reason": "The window rests on forecast days."}
    until = ends + timedelta(days=FOLLOW_UP_DAYS)
    after = [lk for lk in looks if (d := _d(lk.get("date"))) and starts <= d <= until and lk.get("class") in SCORED]
    hit = next((lk for lk in sorted(after, key=lambda x: str(x.get("date"))) if lk.get("class") in BEHIND), None)
    if hit is not None:
        return {**base, "impact_observed": "yes", "look_date": str(hit.get("date"))[:10],
                "look_class": hit.get("class"), "look_type": hit.get("type"),
                "z_ndvi": (hit.get("z") or {}).get("ndvi")}
    if after:
        return {**base, "impact_observed": "no", "looks_checked": len(after)}
    return {**base, "impact_observed": "not_seen_yet" if as_of < until else "not_seen"}


def evidence_tier(alert_type: str, *, forecast: bool, stage_from_canopy: bool) -> str:
    """S8 evidence tier: weather only, or weather placed on the farm's own satellite-fitted timing."""
    if alert_type in ("heat", "dry_spell", "heavy_rain"):
        return "weather (forecast)" if forecast else "weather"
    return "satellite+weather" if stage_from_canopy else "weather"


def refresh(alerts: list, looks: list[dict], as_of: date, *, village_context: bool, stage_from_canopy: bool) -> list:
    """Alerts whose evidence gains a tier or a changed impact (to be written back)."""
    changed = []
    for a in alerts:
        ev = dict(a.evidence or {})
        forecast = bool(ev.get("forecast"))
        tier = evidence_tier(a.type, forecast=forecast, stage_from_canopy=stage_from_canopy)
        end = _d(ev.get("end")) or a.expires
        imp = impact_of(a.type, a.starts, end, looks, as_of, village_context=village_context, forecast=forecast)
        new = {**ev, "tier": tier}
        if imp is not None:
            new["impact"] = imp
        if new != ev:
            changed.append(a.model_copy(update={"evidence": new}))
    return changed
