"""The crop's stage calendar for one parcel: which stage each stretch of the season falls in.

The farm page draws these as bands behind the map timeline and the charts. Archived
images carry the stage of the run that archived them (one run archives the whole
season, so every image would say the same stage); this rebuilds the calendar from
the same rule the engine uses for the stage of the day (``engine._crop_stage``):
the sowing the run settled on, the field's fitted season stretch, and the
Knowledge Library's stages for the crop at that place.

Expected stages, not observed ones: a band says which stage the crop's own clock
puts that date in.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Optional

logger = logging.getLogger(__name__)

MAX_DAYS = 400


def _date(v: Any) -> Optional[date]:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def harvest_cut(parcel: Any, state: Any) -> Optional[date]:
    """The day the crop is over: the farmer's declared harvest, else the harvest seen in
    the imagery. From this day the stage is ``harvested``, whatever the indices do after
    it (weeds or the next crop greening the field are not this crop's maturity)."""
    return _date(getattr(parcel, "declared_harvest", None)) or _date(getattr(state, "harvest_observed", None))


def stage_on(schedule: Optional[list[dict]], day: Optional[date]) -> Optional[str]:
    """The schedule's stage on ``day`` (None outside it or without a schedule)."""
    if not schedule or day is None:
        return None
    iso = day.isoformat()
    if iso < schedule[0]["start"]:
        return "pre-sowing"
    for band in schedule:
        if band["start"] <= iso <= band["end"]:
            return band["stage"]
    return schedule[-1]["stage"] if iso > schedule[-1]["end"] else None


def stage_schedule(parcel: Any, state: Any) -> Optional[list[dict]]:
    """``[{"stage", "start", "end"}, ...]`` from sowing to the end of the season, or None."""
    crop = (getattr(parcel, "declared_crop", None) or "").strip()
    if not crop or state is None:
        return None
    if getattr(state, "stage", None) == "no_crop_seen":
        return None                    # no crop cycle in the imagery: no crop calendar to draw
    model = dict(getattr(state, "sowing_model", None) or {})
    if model.get("used") and model.get("date"):
        sow, stretch = _date(model["date"]), float(model.get("stretch") or 1.0)
    else:
        sow = _date(getattr(state, "sowing_p50", None)) or _date(getattr(parcel, "declared_sowing", None))
        stretch = 1.0
    if sow is None:
        return None

    from monitoring_package import ensure_importable

    ensure_importable()
    from src.raster import engine
    from src.raster import knowledge as kn

    lgd = getattr(parcel, "lgd", None)
    location = {k: getattr(lgd, k, None) for k in ("state", "district", "taluka")} if lgd else {}
    location = {k: v for k, v in location.items() if v}
    kb = kn.EngineKnowledge(getattr(state, "season", None) or "kharif", None, location or None)
    curves = kb.curves({crop})
    key = crop if crop in curves else next((k for k in curves if k.lower() == crop.lower()), None)
    if key is None:
        return None
    curve = curves[key]

    end = sow + timedelta(days=int(curve.season_days * stretch * 1.1))
    for v in (getattr(state, "harvest_end", None), getattr(state, "as_of", None)):
        d = _date(v)
        if d and d > end:
            end = d
    end = min(end, sow + timedelta(days=MAX_DAYS))
    cut = harvest_cut(parcel, state)
    if cut and cut > end:
        end = min(cut, sow + timedelta(days=MAX_DAYS))

    out: list[dict] = []
    day = sow
    while day <= end:
        name = "harvested" if cut and day >= cut else engine._crop_stage(kb, key, sow, day, stretch, curve, False)
        if out and out[-1]["stage"] == name:
            out[-1]["end"] = day.isoformat()
        else:
            out.append({"stage": name, "start": day.isoformat(), "end": day.isoformat()})
        day += timedelta(days=1)
    return out


def safe_stage_schedule(parcel: Any, state: Any) -> Optional[list[dict]]:
    """``stage_schedule`` that never breaks the farm page: None when it cannot be built."""
    try:
        return stage_schedule(parcel, state)
    except Exception as exc:  # noqa: BLE001 - a display aid only
        logger.warning("stage schedule for %s failed: %s", getattr(parcel, "parcel_id", "?"), exc)
        return None
