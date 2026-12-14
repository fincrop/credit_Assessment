"""Parcel State Updater (WP7): registered parcels -> raster engine -> ParcelSeasonState + GeoTIFF archive.

For one as-of date:
  1. take the active parcels (optionally one village or a list of ids) and group
     them by place, so one engine run covers one village grid;
  2. run the raster engine with the parcels as its fields, the declared crop as
     the crop and the farmer's sowing date as a sowing record;
  3. write one ``ParcelSeasonState`` per parcel (rerunning the same date replaces it);
  4. turn the run's pest / disease risk windows into alerts (WP8; never detections),
     and store the village baseline (WP6): village curve vs its normal, onset, cohort;
  5. clip every product raster of the run (NDVI, NDRE, NDMI, anomaly, stress,
     radar, sowing, stage; one per scene date) to the parcel and archive each as
     a GeoTIFF with the crop and stage of that date (Supabase bucket);
  6. upload the run's new satellite cache files to the bucket, so the next run
     (next week, or after a server restart) downloads only new scenes.

Run from backend/:

    python -m farm_monitoring.state_updater --as-of 2026-08-15 --parcel pcl_...
    python -m farm_monitoring.state_updater --as-of 2026-10-01 --village Bhojgaon
"""
from __future__ import annotations

import argparse
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import sitepaths  # noqa: F401  (backend/common on sys.path when run with -m)

from fi_platform.storage import Alert, Parcel, ParcelSeasonState, Storage, VillageBaseline, village_key

logger = logging.getLogger(__name__)

MONITORABLE = ("active",)

# Forecast weather alerts (IMD categories). Risk windows from the Open-Meteo forecast, never observations.
HEAVY_RAIN_MM = 64.5            # IMD "heavy rain" (24 h)
VERY_HEAVY_RAIN_MM = 115.6      # IMD "very heavy rain"
HEAT_TMAX_C = 40.0              # IMD heat-wave floor for the plains
SEVERE_HEAT_TMAX_C = 45.0       # IMD: heat wave regardless of the normal
DRY_DAY_MM = 2.5                # IMD rainy-day threshold
DRY_SPELL_DAYS = 10
LONG_DRY_SPELL_DAYS = 14
DRY_SPELL_MONTHS = (6, 7, 8, 9)  # monsoon months: a break in the rains matters; Oct-May is dry by climate
LATE_STAGES = ("maturity", "boll_opening", "harvest", "harvested", "senescence", "fallow")
FORECAST_DAYS = 16
FORECAST_RECENT_DAYS = 2        # forecast only when the run is for (about) today
CONFIRMED_STATUSES = ("confirmed", "provisional")
# Monitoring follows the crop: imagery from a little before sowing (the engine needs
# bare soil to see emergence) up to the farmer's expected harvest plus a short grace.
PRE_SOWING_DAYS = 30
HARVEST_GRACE_DAYS = 15
SHARED_RUN_DAYS = 10
NO_CROP_SEEN_DAS = 45
ARCHIVE_WORKERS = 8              # parallel image uploads per farm (network-bound)
SOWING_CHECK_DAYS = 14          # canopy this far from the declared date: the declared sowing is corrected           # a sown field crop shows a canopy rise well within this many days            # parcels of one village whose cycles end this close share an engine run
CLASS_PRODUCTS = ("stress_class", "stage")


@dataclass
class ParcelOutcome:
    parcel_id: str
    state_id: Optional[str] = None
    stage: Optional[str] = None
    status: Optional[str] = None
    rasters: int = 0
    alerts_new: int = 0
    skipped: Optional[str] = None


@dataclass
class UpdateReport:
    run_id: str
    as_of: date
    season: str
    year: int
    parcels: list[ParcelOutcome] = field(default_factory=list)
    cache_files_uploaded: int = 0
    baselines: list[str] = field(default_factory=list)
    seconds: float = 0.0
    webhooks: dict = field(default_factory=dict)       # WP8: alert.created delivery counts per status

    def to_dict(self) -> dict:
        return {"run_id": self.run_id, "as_of": self.as_of.isoformat(), "season": self.season, "year": self.year,
                "cache_files_uploaded": self.cache_files_uploaded, "baselines": self.baselines,
                "webhooks": self.webhooks,
                "seconds": round(self.seconds, 1),
                "parcels": [vars(p) for p in self.parcels]}


# ------------------------------------------------------------------ helpers
def season_for(as_of: date) -> str:
    return "kharif" if 6 <= as_of.month <= 10 else "rabi"


def season_year(as_of: date, season: str) -> int:
    return as_of.year if season != "rabi" or as_of.month >= 9 else as_of.year - 1


def _day(text: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(text)[:10]) if text else None
    except ValueError:
        return None


def _group_key(p: Parcel) -> tuple:
    lgd = p.lgd
    return (lgd.state or "", lgd.district or "", lgd.taluka or "", lgd.village or "")


def _place_inputs(p: Parcel) -> dict:
    lgd = p.lgd
    return {k: v for k, v in {"state": lgd.state, "district": lgd.district, "taluka": lgd.taluka,
                              "village": lgd.village}.items() if v}


def _engine_field(p: Parcel) -> dict:
    return {
        "field_id": p.parcel_id,
        "crop": p.declared_crop or "",
        "confidence": 0.8,                     # a declared crop: the engine's phenology check verifies it
        "geometry": p.geometry,
        "area_ha": p.area_ha,
        "name": p.external_ref or p.parcel_id,
        "classification": {"status": "declared"},
    }


def state_from_record(p: Parcel, rec: dict, *, season: str, year: int, as_of: date, run_id: str,
                      document: dict) -> ParcelSeasonState:
    """The engine's per-field record as the stored parcel state. Nothing is invented."""
    sowing = rec.get("sowing") or {}
    harvest_window = ((rec.get("harvest") or {}).get("window")) or {}
    stress = rec.get("stress") or {}
    status = rec.get("status")
    observed = rec.get("crop") if status in CONFIRMED_STATUSES else \
        ((rec.get("phenology_check") or {}).get("best_alternative") or None)
    # Decision 4.7 / 4.18: a village-context parcel is too small for its own pixels to
    # describe it (edge pixels dominate), so no parcel stress, look classes or yield index.
    small = p.pixel_class == "village_context"
    sowing_model = dict(rec.get("sowing_model") or {})
    if rec.get("sowing_evidence"):                  # S9: cues, satellite-only estimate, radar looks per track
        sowing_model["evidence"] = rec["sowing_evidence"]
    clock = crop_clock_start(p)
    if clock and p.declared_sowing and clock != p.declared_sowing:
        sowing_model["transplanted_on"] = p.declared_sowing.isoformat()
        sowing_model["nursery_days"] = (p.declared_sowing - clock).days
    sowing_dates = (_day(sowing.get("p10")), _day(sowing.get("date")), _day(sowing.get("p90")))
    check = declared_sowing_check(p, sowing_model)
    if check:
        sowing_model["declared_check"] = check
        if check["status"] == "corrected":
            seen = date.fromisoformat(check["observed"])
            sowing_dates = (seen - timedelta(days=7), seen, seen + timedelta(days=7))
    harvest = rec.get("harvest") or {}
    stage = rec.get("stage")
    das = rec.get("das") if isinstance(rec.get("das"), int) else None
    if check and check["status"] == "corrected":
        das = (as_of - sowing_dates[1]).days
    # A declared crop whose canopy never rose, well after sowing, is not "maturing":
    # say that no crop cycle is seen, with no harvest window or yield.
    no_crop = rec.get("phenology_status") == "no_cycle" and das is not None and das >= NO_CROP_SEEN_DAS
    if no_crop:
        stage, harvest_window, observed = "no_crop_seen", {}, None
    elif p.declared_harvest and as_of >= p.declared_harvest:
        stage = "harvested"            # the farmer's harvest ends the crop, whatever greens up later
    looks = [_look(lk) for lk in rec.get("looks") or []]
    if small:
        looks = [{**{k: v for k, v in lk.items() if k in ("date", "das")}, "class": "village_context"}
                 for lk in looks]
    return ParcelSeasonState(
        parcel_id=p.parcel_id, season=season, year=year, as_of=as_of, run_id=run_id,
        crop_declared=p.declared_crop, crop_observed=observed,
        sowing_p10=sowing_dates[0], sowing_p50=sowing_dates[1], sowing_p90=sowing_dates[2],
        stage=stage,
        health_percentile=None,                # village-cohort percentile: not produced by this engine run yet
        stress_class=(stress.get("latest_class") if stress.get("status") == "scored"
                      and stress.get("reference") != "none" and not small else None),
        harvest_start=_day(harvest_window.get("start")), harvest_end=_day(harvest_window.get("end")),
        harvest_observed=_day(harvest.get("date")) if harvest.get("observed") and not no_crop else None,
        picks=list((rec.get("harvest") or {}).get("picks") or []),
        low_resolution=bool(rec.get("low_resolution")),
        pixel_class=p.pixel_class,
        das=das,
        sowing_model=sowing_model,
        last_clear_observation=_day(rec.get("last_clear_observation")),
        looks=looks,
        gap_fills=list(rec.get("gap_fills") or []),
        weather=_weather(document),
        yield_estimate=({"basis": "no_crop_seen", "note": "No crop cycle seen in the imagery."} if no_crop else
                        {"basis": "village_context",
                         "note": "Plot too small for a parcel estimate; see the village baseline."} if small else
                        {k: v for k, v in (rec.get("yield") or {}).items()
                         if k in ("basis", "yield_index", "yield_t_ha", "yield_p10", "yield_p90", "label", "note",
                                  "index_p10", "index_p90", "observed_window_share",
                                  "radiation_use", "combined")}),
        versions=dict(document.get("models") or {}),
        knowledge=dict(document.get("knowledge") or {}),
        phenology_clock=phenology_clock(rec.get("crop") or p.declared_crop, sowing_dates[1], as_of, document),
        water=water_adequacy(sowing_dates[1], as_of, document),
    )


def store_boundary_check(store: Storage, p: Parcel, result: Optional[dict], *, run_id: str, as_of: date,
                         season: str, year: int):
    """Store this run's boundary check (S18) and decide its review stage.

    Not consistent, and the previous check of the same boundary version said the same: ``suggested``
    (two runs agree; it enters the review queue). First time: ``provisional``. A finding a person
    already rejected for this boundary version is not queued again. Never changes the boundary."""
    from fi_platform.storage import BoundaryCheck

    if not result or not result.get("status"):
        return None
    status = result["status"]
    stage = "none"
    if status in ("mixed_sowing", "foreign_area", "extends_beyond", "displaced", "mismatch"):
        history = [c for c in store.boundary_checks.for_subject(p.parcel_id)
                   if c.boundary_version == p.boundary_version and c.run_id != run_id]
        rejected = any(c.decision == "rejected" and c.status == status for c in history)
        prev = next((c for c in history if c.as_of <= as_of), None)
        if rejected:
            stage = "none"
        elif prev is not None and prev.status == status:
            stage = "suggested"
        else:
            stage = "provisional"
    keep = ("reason", "shares", "effective_pixels", "inside_pixels", "extension_pixels", "shift_m", "zones",
            "suggested_geometry", "groups", "pixel_class")
    return store.boundary_checks.put(BoundaryCheck(
        tenant=p.tenant, parcel_id=p.parcel_id, subject_kind="parcel", subject_id=p.parcel_id, run_id=run_id,
        as_of=as_of, season=season, year=year, status=status, review_stage=stage,
        boundary_version=p.boundary_version, method_version=result.get("method_version") or "",
        **{k: result.get(k) for k in keep if result.get(k) is not None}))


def water_adequacy(sowing: Optional[date], as_of: date, document: dict) -> dict:
    """Season water adequacy from the run's village water balance (S14).

    WRSI = 100 x sum(actual ET) / sum(crop water demand) since sowing; MAI = the same over the
    last 28 days. Village bucket (one Kc for the village), so a village-level signal at this
    parcel's timing, not a measurement of the field. Also says where the soil capacity came from."""
    wb = (document.get("knowledge") or {}).get("water_balance") or {}
    out = {"awc_mm": wb.get("awc_mm"), "kc": wb.get("kc"), "awc_scope": wb.get("scope"),
           "awc_source": wb.get("source"), "wrsi_pct": None, "mai_4w_pct": None}
    days = ((document.get("weather") or {}).get("days")) or []
    if sowing is None or not days or not any("aet" in d for d in days):
        return out

    def ratio(lo: date) -> Optional[float]:
        aet = dem = 0.0
        for d in days:
            day = _day(d.get("date"))
            if day and lo <= day <= as_of and d.get("aet") is not None and d.get("demand") is not None:
                aet += float(d["aet"])
                dem += float(d["demand"])
        return round(100.0 * aet / dem, 1) if dem > 0 else None

    out["wrsi_pct"] = ratio(sowing)
    out["mai_4w_pct"] = ratio(max(sowing, as_of - timedelta(days=27)))
    return out


def phenology_clock(crop: Optional[str], sowing: Optional[date], as_of: date, document: dict) -> dict:
    """Growing degree days since sowing from the run's village weather (S6).

    Base temperature and stage clock come from the crop's pack (run knowledge). GDD uses
    (Tmax + Tmin) / 2 - base, floored at 0, on observed days only; None when the crop has
    no base temperature, there is no sowing date, or more than 10 % of the days lack temperature."""
    k = ((document.get("knowledge") or {}).get("crops") or {}).get(crop or "") or {}
    base, clock = k.get("base_temp_c"), k.get("stage_clock") or "das"
    out = {"clock": clock, "base_temp_c": base, "gdd_since_sowing": None, "sowing": sowing.isoformat() if sowing else None}
    if base is None or sowing is None or as_of < sowing:
        return out
    temps = {}
    for d in ((document.get("weather") or {}).get("days") or []):
        day, tx, tn = _day(d.get("date")), d.get("tmax"), d.get("tmin")
        if day and tx is not None and tn is not None:
            temps[day] = (float(tx) + float(tn)) / 2.0
    n, total, missing = (as_of - sowing).days + 1, 0.0, 0
    for i in range(n):
        t = temps.get(sowing + timedelta(days=i))
        if t is None:
            missing += 1
        else:
            total += max(0.0, t - float(base))
    if missing <= 0.10 * n:
        out["gdd_since_sowing"] = round(total)
    return out


def _look(lk: dict) -> dict:
    """One scored satellite look as stored on the parcel state.

    A look the engine could not compare (no same-crop fields and no reference
    curve: every z-score missing) is stored as ``not_compared``, never as healthy.
    """
    out = {k: lk.get(k) for k in ("date", "das", "class", "type", "z", "stressed_fraction", "confirmed", "reference")
           if k in lk}
    z = lk.get("z") or {}
    if lk.get("class") == "healthy" and not any(v is not None for v in z.values()):
        out["class"] = "not_compared"
    return out


def _weather(document: dict) -> dict:
    """Observed village weather of the run plus its forecast days, with season totals."""
    days = ((document.get("weather") or {}).get("days")) or []
    forecast = (document.get("forecast") or {}).get("days") or []
    if not days and not forecast:
        return {}
    rain = [d["rain_mm"] for d in days if isinstance(d.get("rain_mm"), (int, float))]
    tmax = [d["tmax"] for d in days if isinstance(d.get("tmax"), (int, float))]
    tmin = [d["tmin"] for d in days if isinstance(d.get("tmin"), (int, float))]
    return {
        "source": (document.get("weather") or {}).get("source"),
        "days": days,
        "forecast": forecast,
        "totals": {
            "rain_mm": round(sum(rain), 1) if rain else None,
            "rainy_days": sum(1 for r in rain if r >= DRY_DAY_MM),
            "tmax_mean": round(sum(tmax) / len(tmax), 1) if tmax else None,
            "tmin_mean": round(sum(tmin) / len(tmin), 1) if tmin else None,
            "hottest": max(tmax) if tmax else None,
        },
    }


def weather_events(days: list[dict], season: Optional[str] = None) -> list[dict]:
    """Observed weather events in the daily series, by the same IMD rules as the forecast alerts:
    heavy / very heavy rain, heat and severe heat days, and monsoon dry spells (kharif only)."""
    out: list[dict] = []
    for d in days:
        rain, tmax = d.get("rain_mm"), d.get("tmax")
        if isinstance(rain, (int, float)) and rain >= HEAVY_RAIN_MM:
            out.append({"type": "heavy_rain", "severity": "high" if rain >= VERY_HEAVY_RAIN_MM else "moderate",
                        "start": d["date"], "end": d["date"], "value": rain, "unit": "mm",
                        "label": "Very heavy rain" if rain >= VERY_HEAVY_RAIN_MM else "Heavy rain"})
        if isinstance(tmax, (int, float)) and tmax >= HEAT_TMAX_C:
            out.append({"type": "heat", "severity": "high" if tmax >= SEVERE_HEAT_TMAX_C else "moderate",
                        "start": d["date"], "end": d["date"], "value": tmax, "unit": "°C",
                        "label": "Severe heat" if tmax >= SEVERE_HEAT_TMAX_C else "Heat"})
    if season in (None, "kharif"):
        run: list[dict] = []
        for d in days + [{"date": None}]:
            dry = d.get("date") and isinstance(d.get("rain_mm"), (int, float)) and d["rain_mm"] < DRY_DAY_MM
            if dry and (not run or (_day(d["date"]) - _day(run[-1]["date"])).days == 1):
                run.append(d)
                continue
            if len(run) >= DRY_SPELL_DAYS and _day(run[0]["date"]).month in DRY_SPELL_MONTHS:
                out.append({"type": "dry_spell", "severity": "high" if len(run) >= LONG_DRY_SPELL_DAYS else "moderate",
                            "start": run[0]["date"], "end": run[-1]["date"], "value": len(run), "unit": "days",
                            "label": "Long dry spell" if len(run) >= LONG_DRY_SPELL_DAYS else "Dry spell"})
            run = [d] if dry else []
    return sorted(out, key=lambda e: e["start"])


def monitoring_window(p: Parcel, as_of: date) -> tuple[Optional[date], Optional[str]]:
    """(the as-of date to monitor this parcel at, or None with the reason it is skipped).

    Monitoring runs from sowing to the declared harvest: a run after the harvest
    (plus grace) is answered as of the end of the season, never with the next crop.
    """
    if p.declared_sowing and p.declared_sowing > as_of:
        return None, f"not sown yet (sowing {p.declared_sowing.isoformat()})"
    end = as_of
    if p.declared_harvest:
        end = min(as_of, p.declared_harvest + timedelta(days=HARVEST_GRACE_DAYS))
    else:
        # No harvest date: the crop cycle still ends. Stop at the crop's longest
        # expected season (Knowledge Library) plus grace, so a past season is
        # answered for that cycle and never read into the next crop.
        cycle_end = expected_cycle_end(p)
        if cycle_end is not None:
            end = min(as_of, cycle_end)
    return end, None


def declared_sowing_check(p: Parcel, sowing_model: dict) -> Optional[dict]:
    """Does the canopy agree with the farmer's sowing date?

    When the field-timing fit is trusted (``used``) and puts establishment two weeks or
    more from the declared date, the observed date is the sowing estimate (+/- 7 days)
    and the declared one is kept beside it. A transplanted crop is not checked: its
    nursery weeks are invisible from space.
    """
    if not p.declared_sowing or not sowing_model.get("used") or p.sowing_type == "transplanting":
        return None
    shift = sowing_model.get("shift_days")
    observed = sowing_model.get("date")
    if not isinstance(shift, (int, float)) or not observed:
        return None
    if abs(shift) < SOWING_CHECK_DAYS:
        return {"status": "consistent", "declared": p.declared_sowing.isoformat(), "observed": observed,
                "days": int(shift)}
    return {"status": "corrected", "declared": p.declared_sowing.isoformat(), "observed": observed,
            "days": int(shift),
            "note": (f"The canopy started about {abs(int(shift))} days "
                     f"{'before' if shift < 0 else 'after'} the declared sowing date; the observed date is used.")}


def crop_season(p: Parcel, by_month: str) -> Optional[tuple[str, int]]:
    """(season, year) from the crop's own pack when it has no ``by_month`` season, else None.

    The sowing-month rule calls an August or September sowing kharif; a crop the library
    only knows as rabi (potato) would then run with no crop knowledge at all. Its own
    season, nearest to the declared sowing, is used instead; the season year is the
    calendar year the crop was sown in (a rabi crop sown from July on is that year's rabi).
    """
    if not p.declared_crop or not p.declared_sowing:
        return None
    try:
        from fi_core.knowledge import default_library

        lib = default_library()
        lgd = p.lgd
        here = lib.resolve(p.declared_crop, state=lgd.state, district=lgd.district, taluka=lgd.taluka,
                           season=by_month)
        if here.readiness_reason != "season_not_in_library":
            return None
        own = lib.resolve(p.declared_crop, state=lgd.state, district=lgd.district, taluka=lgd.taluka,
                          sowing_date=p.declared_sowing)
    except Exception as exc:  # noqa: BLE001 - knowledge missing must never block a run
        logger.warning("no crop season for %s (%s): %s", p.parcel_id, p.declared_crop, exc)
        return None
    if own.abstain or own.season in (None, by_month, "perennial"):
        return None
    sow = p.declared_sowing
    year = sow.year if own.season != "rabi" or sow.month >= 7 else sow.year - 1
    return own.season, year


def expected_cycle_end(p: Parcel) -> Optional[date]:
    """Sowing + the longest season (last pick for multi-pick crops) + grace, or None.

    None for a perennial crop, an unknown crop, or no sowing date: those run to the as-of date.
    """
    if not p.declared_sowing or not p.declared_crop:
        return None
    try:
        from fi_core.knowledge import resolve

        lgd = p.lgd
        pack = resolve(p.declared_crop, state=lgd.state, district=lgd.district, taluka=lgd.taluka,
                       sowing_date=p.declared_sowing)
    except Exception as exc:  # noqa: BLE001 - knowledge missing must never block a run
        logger.warning("no crop-cycle length for %s (%s): %s", p.parcel_id, p.declared_crop, exc)
        return None
    if pack.abstain or pack.season == "perennial":
        return None
    harvest = pack.block("harvest") or {}
    days = harvest.get("last_pick_das")
    if not days:
        season_days = (pack.block("calendar") or {}).get("season_days") or []
        days = max(season_days) if season_days else None
    if not days:
        return None
    clock = crop_clock_start(p)
    end = clock + timedelta(days=int(days))
    latest = harvest.get("latest_month_day")
    if latest:
        # The pack's calendar cut-off (Telangana cotton: picking ends 31 Dec). A cut-off
        # earlier in the calendar than the first pick falls in the next year.
        earliest = tuple(harvest.get("earliest_month_day") or ())
        same_year = bool(earliest) and tuple(latest) > earliest
        end = min(end, date(clock.year if same_year else clock.year + 1, *latest))
    return end + timedelta(days=HARVEST_GRACE_DAYS)


def crop_clock_start(p: Parcel) -> Optional[date]:
    """The day the crop's clock started: the declared sowing, or for a transplanted crop the
    declared (transplanting) date less the pack's nursery age. The engine's curves, stages
    and harvest timing all count from this day."""
    if not p.declared_sowing:
        return None
    if p.sowing_type != "transplanting" or not p.declared_crop:
        return p.declared_sowing
    try:
        from fi_core.knowledge import resolve

        lgd = p.lgd
        pack = resolve(p.declared_crop, state=lgd.state, district=lgd.district, taluka=lgd.taluka,
                       sowing_date=p.declared_sowing)
        age = (pack.block("calendar") or {}).get("transplant_age_days") if not pack.abstain else None
    except Exception as exc:  # noqa: BLE001 - knowledge missing must never block a run
        logger.warning("no nursery age for %s (%s): %s", p.parcel_id, p.declared_crop, exc)
        age = None
    return p.declared_sowing - timedelta(days=int(age or 0))


def raster_stats(data: bytes, product: str) -> dict:
    """Mean (continuous products) or class shares (class products) of the parcel's pixels,
    and the clip's lat/lon bounds [[south, west], [north, east]]."""
    from farm_monitoring.preview import RASTER_LOCK

    with RASTER_LOCK:
        return _raster_stats(data, product)


def _raster_stats(data: bytes, product: str) -> dict:
    import numpy as np
    from rasterio.io import MemoryFile
    from rasterio.warp import transform_bounds

    with MemoryFile(data) as mem, mem.open() as src:
        arr = src.read(1, masked=True).astype("float64")
        w, s_, e, n = transform_bounds(src.crs, "EPSG:4326", *src.bounds)
    vals = np.asarray(arr.compressed(), dtype="float64")
    vals = vals[np.isfinite(vals)]
    out: dict = {"bounds": [[s_, w], [n, e]], "valid_pixels": int(vals.size)}
    if not vals.size:
        return out
    if product in CLASS_PRODUCTS:
        codes, counts = np.unique(vals[vals > 0].astype(int), return_counts=True)
        total = counts.sum()
        out["class_share"] = {str(int(c)): round(float(k) / total, 3) for c, k in zip(codes, counts)} if total else {}
    else:
        out["mean"] = round(float(vals.mean()), 4)
        out["p10"] = round(float(np.percentile(vals, 10)), 4)
        out["p90"] = round(float(np.percentile(vals, 90)), 4)
    return out


def clip_to_parcel(cog: Path, geometry: dict) -> Optional[bytes]:
    """The product raster cut to the parcel (pixels outside it are nodata), as GeoTIFF bytes."""
    from farm_monitoring.preview import RASTER_LOCK

    with RASTER_LOCK:
        return _clip_to_parcel(cog, geometry)


def _clip_to_parcel(cog: Path, geometry: dict) -> Optional[bytes]:
    import rasterio
    from rasterio.io import MemoryFile
    from rasterio.mask import mask
    from rasterio.warp import transform_geom

    with rasterio.open(cog) as src:
        geom = transform_geom("EPSG:4326", src.crs, geometry)
        nodata = src.nodata if src.nodata is not None else (0 if src.dtypes[0].startswith("uint") else -9999)
        try:
            data, transform = mask(src, [geom], crop=True, all_touched=True, nodata=nodata)
        except ValueError:                     # the parcel does not overlap this raster
            return None
        profile = src.profile.copy()
        for key in ("blockxsize", "blockysize", "tiled", "interleave", "compress", "photometric"):
            profile.pop(key, None)
        profile.update(driver="GTiff", height=data.shape[1], width=data.shape[2], transform=transform,
                       nodata=nodata, compress="deflate")
        tags = src.tags()
    with MemoryFile() as mem:
        with mem.open(**profile) as dst:
            dst.write(data)
            dst.update_tags(**tags)
        return mem.read()


def _quantiles(days: list[date]) -> dict:
    if not days:
        return {"p10": None, "p50": None, "p90": None}
    days = sorted(days)
    pick = lambda q: days[min(len(days) - 1, int(round(q * (len(days) - 1))))].isoformat()  # noqa: E731
    return {"p10": pick(0.1), "p50": pick(0.5), "p90": pick(0.9)}


def cohort_summary(records: list[dict], sowing_used: Optional[dict] = None) -> dict:
    """Per crop: how many monitored parcels, their sowing spread, stages, stress and record status.

    ``sowing_used`` maps field id -> the sowing date the parcel state uses (the canopy-corrected
    date where the declared one was corrected, D-1); the engine record's date is the fallback."""
    from collections import Counter

    sowing_used = sowing_used or {}
    by_crop: dict[str, list[dict]] = {}
    for r in records:
        by_crop.setdefault(str(r.get("crop") or "unknown"), []).append(r)
    out = {}
    for crop, rows in sorted(by_crop.items()):
        sow = [d for d in (sowing_used.get(str(r.get("field_id"))) or _day((r.get("sowing") or {}).get("date"))
                           for r in rows) if d]
        out[crop] = {
            "n": len(rows),
            "sowing": _quantiles(sow),
            "stages": dict(Counter(str(r.get("stage") or "unknown") for r in rows)),
            "stress": dict(Counter(str((r.get("stress") or {}).get("latest_class") or "not_scored") for r in rows)),
            "status": dict(Counter(str(r.get("status") or "unknown") for r in rows)),
        }
    return out


RISK_WINDOW_KINDS = ("pest_risk_window", "disease_risk_window", "heat_stress_window", "cold_stress_window")


def alerts_from_risk(parcel_id: str, windows: list[dict]) -> list[Alert]:
    """The engine's risk windows as typed alerts: pest / disease, and stage-aware heat / cold (S5).
    Risk windows, never detections or observed damage."""
    out = []
    for w in windows:
        kind = w.get("kind")
        if kind not in RISK_WINDOW_KINDS:
            continue
        starts, expires = _day(w.get("start")), _day(w.get("expires"))
        if not starts or not expires:
            continue
        out.append(Alert(parcel_id=parcel_id, type=kind, severity=w.get("severity") or "moderate",
                         starts=starts, expires=expires, rule_id=w.get("rule_id"), agent=w.get("agent"),
                         stage=w.get("stage"),
                         evidence={**(w.get("evidence") or {}), "end": w.get("end"), "days": w.get("days"),
                                   "rule_status": w.get("status"), "source": w.get("source"),
                                   "forecast": bool(w.get("forecast"))},
                         note=w.get("note") or "Weather and crop stage favour this; a risk window, not a detection."))
    return out


def weather_alerts_from_forecast(parcel_id: str, forecast: Optional[dict], season: str,
                                 stage: Optional[str]) -> list[Alert]:
    """Heavy rain, heat and dry-spell windows from the forecast days. Never detections."""
    days = (forecast or {}).get("days") or []
    if not days or stage in ("harvested", "fallow"):
        return []
    note = "Forecast weather; a risk window, not an observation."
    out: list[Alert] = []
    for d in days:
        day = _day(d.get("date"))
        rain, tmax = d.get("rain_mm") or 0.0, d.get("tmax")
        if day and rain >= HEAVY_RAIN_MM:
            out.append(Alert(parcel_id=parcel_id, type="heavy_rain",
                             severity="high" if rain >= VERY_HEAVY_RAIN_MM else "moderate",
                             starts=day, expires=day, rule_id="FCST-IMD-HEAVY-RAIN", stage=stage,
                             evidence={"rain_mm": rain, "forecast": True, "source": "open_meteo_forecast"}, note=note))
        if day and tmax is not None and tmax >= HEAT_TMAX_C:
            out.append(Alert(parcel_id=parcel_id, type="heat",
                             severity="high" if tmax >= SEVERE_HEAT_TMAX_C else "moderate",
                             starts=day, expires=day, rule_id="FCST-IMD-HEAT", stage=stage,
                             evidence={"tmax_c": tmax, "forecast": True, "source": "open_meteo_forecast"}, note=note))
    # A dry spell is only news inside the monsoon and before the crop matures; rabi is mostly
    # irrigated and dry by climate. Outside that it would alarm on normal weather.
    if season == "kharif" and (stage or "") not in LATE_STAGES:
        run: list[date] = []
        spells = []
        for d in days:
            day = _day(d.get("date"))
            if day and (d.get("rain_mm") or 0.0) < DRY_DAY_MM and (not run or (day - run[-1]).days == 1):
                run.append(day)
            else:
                if len(run) >= DRY_SPELL_DAYS:
                    spells.append(run)
                run = [day] if day and (d.get("rain_mm") or 0.0) < DRY_DAY_MM else []
        if len(run) >= DRY_SPELL_DAYS:
            spells.append(run)
        for sp in [s for s in spells if s[0].month in DRY_SPELL_MONTHS]:
            out.append(Alert(parcel_id=parcel_id, type="dry_spell",
                             severity="high" if len(sp) >= LONG_DRY_SPELL_DAYS else "moderate",
                             starts=sp[0], expires=sp[-1], rule_id="FCST-IMD-DRY-SPELL", stage=stage,
                             evidence={"days": len(sp), "forecast": True, "source": "open_meteo_forecast"}, note=note))
    return out


def store_alerts(store: Storage, parcel_id: str, candidates: list[Alert], slack_days: int = 3,
                 created: Optional[list] = None) -> int:
    """Add new windows; a window of the same rule overlapping a stored one updates it instead.

    Each run re-estimates sowing, so the same pest window comes back a few days
    shifted. It is the same risk, so the stored alert keeps its id (and its
    delivery record) and takes the newer dates. Returns the number of new alerts.
    """
    existing = store.alerts.for_parcel(parcel_id)
    new = 0
    for cand in candidates:
        near = [a for a in existing if a.type == cand.type and a.rule_id == cand.rule_id
                and (cand.starts - a.expires).days <= slack_days and (a.starts - cand.expires).days <= slack_days]
        # the stored window closest in time to this one (not merely the first that touches it)
        match = min(near, key=lambda a: abs((a.starts - cand.starts).days) + abs((a.expires - cand.expires).days),
                    default=None)
        if match is None:                 # matched only against earlier runs' alerts: two spells
            if store.alerts.add(cand):     # in one run stay two windows
                new += 1
                if created is not None:
                    created.append(cand.alert_id)
            continue
        if (match.starts, match.expires, match.severity) != (cand.starts, cand.expires, cand.severity):
            updated = match.model_copy(update={
                "starts": cand.starts, "expires": max(cand.expires, cand.starts), "severity": cand.severity,
                "stage": cand.stage, "evidence": {**cand.evidence, "updated_by_run": True}, "note": cand.note})
            store.alerts.replace(updated)
            existing.remove(match)        # one stored alert takes one re-estimated window
    return new


def _stage_on(rec: dict, day: Optional[date], schedule: Optional[list] = None,
              fallback: Optional[str] = None) -> Optional[str]:
    """The crop's stage on the scene date ``day``, from the parcel's stage calendar
    (harvested from the declared or seen harvest on); the record's stage without one."""
    from farm_monitoring.stage_schedule import stage_on

    return stage_on(schedule, day) or fallback or rec.get("stage")


# ------------------------------------------------------------------ the updater
def update_parcels(store: Storage, parcels: Iterable[Parcel], *, as_of: date, season: Optional[str] = None,
                   blobs: Any = None, cache_root: Optional[Path] = None, run_id: Optional[str] = None,
                   out_root: Optional[Path] = None, village_normal: bool = True,
                   forecast_days: Optional[int] = None,
                   engine_run: Optional[Callable[..., dict]] = None,
                   progress: Callable[[str], None] = lambda m: logger.info(m)) -> UpdateReport:
    import cache_sync

    from classification_monitoring.monitoring_runner import _district_rows, _jsonable, _knowledge_zone, raster_root
    from farm_monitoring.archive import archive_raster, default_blob_store

    season_asked = season                   # None: each parcel takes the season of its own sowing
    season = season or season_for(as_of)
    if forecast_days is None:               # a forecast only means something for a run about today
        forecast_days = FORECAST_DAYS if (date.today() - as_of).days <= FORECAST_RECENT_DAYS else 0
    year = season_year(as_of, season)
    run_id = run_id or f"fmrun_{as_of.isoformat()}_{uuid.uuid4().hex[:6]}"
    blobs = blobs if blobs is not None else default_blob_store()
    report = UpdateReport(run_id=run_id, as_of=as_of, season=season, year=year)
    t0 = time.time()
    created_by_tenant: dict[str, list[str]] = {}       # new alert ids, for alert.created webhooks
    parcels = list(parcels)

    # One engine run per place, season and as-of date: a parcel is monitored in the
    # season of its own sowing, up to its own harvest.
    groups: dict[tuple, list[Parcel]] = {}
    pending: dict[tuple, list[tuple[date, Parcel]]] = {}
    for p in parcels:
        if p.status not in MONITORABLE:
            report.parcels.append(ParcelOutcome(p.parcel_id, skipped=f"status {p.status}"))
            continue
        if (p.geometry or {}).get("type") not in ("Polygon", "MultiPolygon"):
            report.parcels.append(ParcelOutcome(p.parcel_id, skipped="no polygon boundary"))
            continue
        p_as_of, why = monitoring_window(p, as_of)
        if p_as_of is None:
            report.parcels.append(ParcelOutcome(p.parcel_id, skipped=why))
            continue
        p_season = season_asked or (season_for(p.declared_sowing) if p.declared_sowing else season_for(p_as_of))
        p_year = season_year(p.declared_sowing or p_as_of, p_season)
        if not season_asked:
            own = crop_season(p, p_season)
            if own is not None:
                p_season, p_year = own
        pending.setdefault((_group_key(p), p_season, p_year), []).append((p_as_of, p))

    # Neighbours whose cycles end within a few days share one engine run (one fetch, and a
    # village cohort to compare with), as of the latest of those ends; the extra days stay
    # inside the harvest grace.
    for (key, p_season, p_year), items in pending.items():
        items.sort(key=lambda t: t[0])
        cluster: list[tuple[date, Parcel]] = []
        for item in items + [None]:
            if item is not None and (not cluster or (item[0] - cluster[0][0]).days <= SHARED_RUN_DAYS):
                cluster.append(item)
                continue
            if cluster:
                groups[(key, p_season, p_year, max(d for d, _ in cluster))] = [q for _, q in cluster]
            cluster = [item] if item is not None else []

    if engine_run is None:
        from monitoring_package import ensure_importable

        ensure_importable()
        from src.raster import engine

        def engine_run(req, progress):
            return engine.run(req, progress=progress)

        make_request = engine.VillageRequest
    else:
        from types import SimpleNamespace

        make_request = lambda **kw: SimpleNamespace(**kw)  # noqa: E731 - tests inject a fake engine

    for n, ((key, g_season, g_year, g_as_of), members) in enumerate(sorted(groups.items(), key=lambda kv: kv[0]), 1):
        place = _place_inputs(members[0])
        label = place.get("village") or place.get("district") or "unplaced"
        progress(f"[{n}/{len(groups)}] {label}: {len(members)} parcel(s), {g_season} {g_year}, as of {g_as_of}")
        clock = {p.parcel_id: crop_clock_start(p) for p in members if p.declared_sowing}
        sowings = list(clock.values())
        window_start = min(sowings) - timedelta(days=PRE_SOWING_DAYS) if sowings else None
        g_forecast = forecast_days if (date.today() - g_as_of).days <= FORECAST_RECENT_DAYS else 0
        out_dir = (out_root or raster_root() / "farm_monitoring") / run_id / f"group_{n}"
        zone_id, location, zone_source = _knowledge_zone(place)
        crops = sorted({p.declared_crop for p in members if p.declared_crop})
        req = make_request(
            fields=[_engine_field(p) for p in members], year=g_year, as_of=g_as_of, season=g_season,
            out_dir=out_dir, window_start=window_start, detail=True, adapt_to_field=True, impute=True,
            cache_root=cache_root, district_yields=_district_rows(place, crops),
            sowing_records=clock,
            name=f"Farm Monitoring {label}", village_normal=village_normal,
            lineage={"run_id": run_id, "village": place.get("village"), "knowledge_zone_source": zone_source,
                     "sowing_types": {p.parcel_id: p.sowing_type for p in members if p.sowing_type}},
            zone_id=zone_id, location=location, forecast_days=g_forecast,
            # P5: village soil water capacity from the soil map, and the village drought panel
            # (both cached per village; the quick path skips the extra Earth Engine pulls).
            soil_map=village_normal, drought_panel=village_normal,
            boundary_check=village_normal,       # S18: pixel-level boundary check (no extra Earth Engine pull)
        )
        started = time.time()
        try:
            document = _jsonable(engine_run(req, progress=progress))
        except Exception as exc:  # noqa: BLE001 - one village failing must not stop the sweep
            logger.exception("engine run failed for %s", label)
            report.parcels += [ParcelOutcome(p.parcel_id, skipped=f"engine failed: {str(exc)[:200]}") for p in members]
            continue
        records = {str(r.get("field_id")): r for r in document.get("records") or []}
        products = ((document.get("rasters") or {}).get("products")) or []
        risk_by_field = ((document.get("risk") or {}).get("by_field")) or {}
        sowing_used: dict[str, date] = {}            # D-1: the cohort spread uses each parcel's state sowing
        member_rows: list[dict] = []                 # D-2: per-parcel cohort rows, scoped at read time

        for p in members:
            rec = records.get(p.parcel_id)
            if rec is None:
                report.parcels.append(ParcelOutcome(p.parcel_id, skipped="no record from the engine"))
                continue
            check = store_boundary_check(store, p, rec.get("boundary_check"), run_id=run_id, as_of=g_as_of,
                                         season=g_season, year=g_year)
            st = state_from_record(p, rec, season=g_season, year=g_year, as_of=g_as_of, run_id=run_id,
                                   document=document)
            if check is not None:
                st = st.model_copy(update={"boundary": {"check_id": check.check_id, "status": check.status,
                                                        "review_stage": check.review_stage,
                                                        "effective_pixels": check.effective_pixels,
                                                        "inside_pixels": check.inside_pixels,
                                                        "boundary_version": check.boundary_version}})
            state = store.states.put(st)
            if state.sowing_p50:
                sowing_used[p.parcel_id] = state.sowing_p50
            from farm_monitoring.baseline_scope import member_row
            member_rows.append(member_row(p, state, rec, risk_by_field.get(p.parcel_id)))
            archived = 0
            from farm_monitoring.stage_schedule import safe_stage_schedule

            schedule = safe_stage_schedule(p, state)
            def _archive_one(item, p=p, rec=rec, state=state, schedule=schedule) -> int:
                cog = out_dir / item["cog"] if item.get("cog") else None
                if cog is None or not cog.is_file():
                    return 0
                try:
                    data = clip_to_parcel(cog, p.geometry)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("clip failed for %s %s: %s", p.parcel_id, item.get("cog"), exc)
                    return 0
                if not data:
                    return 0
                day = _day(item.get("date"))
                product = str(item.get("product") or "other")
                try:
                    stats = raster_stats(data, product)
                except Exception as exc:  # noqa: BLE001 - statistics are a convenience, never fatal
                    logger.warning("raster stats failed for %s %s: %s", p.parcel_id, item.get("cog"), exc)
                    stats = {}
                if stats.get("valid_pixels") == 0:
                    return 0                   # cloud over the whole parcel on this date: nothing to show
                archive_raster(store, blobs, p, product, data, observed_on=day,
                               season=g_season, year=g_year, sensor=item.get("sensor"),
                               clear_fraction=item.get("clear_fraction"), crop=p.declared_crop or rec.get("crop"),
                               bounds=stats.pop("bounds", None),
                               stage=_stage_on(rec, day, schedule, state.stage), source_run=run_id,
                               meta={"note": item.get("note") or "", "as_of": g_as_of.isoformat(),
                                     "legend": item.get("legend"), "stats": stats,
                                     **({"imputed": True, "quality": (item.get("quality") or {}).get(p.parcel_id)}
                                        if item.get("imputed") and (item.get("quality") or {}).get(p.parcel_id)
                                        else {})})
                return 1

            # Each image is three uploads and a row; they wait on the network, so send several at once.
            if ARCHIVE_WORKERS > 1 and len(products) > 1:
                from concurrent.futures import ThreadPoolExecutor

                with ThreadPoolExecutor(ARCHIVE_WORKERS) as pool:
                    archived = sum(pool.map(_archive_one, products))
            else:
                archived = sum(_archive_one(item) for item in products)
            candidates = (alerts_from_risk(p.parcel_id, risk_by_field.get(p.parcel_id) or [])
                          + weather_alerts_from_forecast(p.parcel_id, document.get("forecast"), g_season, state.stage))
            created: list[str] = []
            new_alerts = store_alerts(store, p.parcel_id, candidates, created=created)
            created_by_tenant.setdefault(p.tenant, []).extend(created)
            # S8 + S16: evidence tier on every alert; exposure -> impact from this parcel's scored looks
            # (re-checked each run, as new clear looks arrive). Never a cause, never a detection.
            from farm_monitoring import impact as _impact
            for changed in _impact.refresh(store.alerts.for_parcel(p.parcel_id), state.looks, state.as_of,
                                           village_context=p.pixel_class == "village_context",
                                           stage_from_canopy=bool((state.sowing_model or {}).get("used"))):
                store.alerts.replace(changed)
            report.parcels.append(ParcelOutcome(p.parcel_id, state_id=state.state_id, stage=state.stage,
                                                status=rec.get("status"), rasters=archived, alerts_new=new_alerts))

        baseline = store.baselines.put(VillageBaseline(
            village_key=village_key(members[0].lgd), lgd=members[0].lgd, season=g_season, year=g_year,
            as_of=g_as_of,
            run_id=run_id, parcel_count=len(members), village_condition=document.get("village_condition"),
            onset=document.get("onset"), cohort=cohort_summary(list(records.values()), sowing_used),
            drought=document.get("drought") or {}, members=member_rows,
            risk_summary={k: v for k, v in (document.get("risk") or {}).items() if k != "by_field"},
            knowledge=dict(document.get("knowledge") or {})))
        report.baselines.append(baseline.baseline_id)
        report.cache_files_uploaded += cache_sync.push_changed(started)

    # WP8: signed alert.created webhooks for the alerts this run created (failures stay pending
    # and are retried by the next dispatch).
    for tenant, ids in created_by_tenant.items():
        if not ids:
            continue
        try:
            from farm_monitoring import webhooks as _wh
            alerts = [a for a in (store.alerts.get(i) for i in ids) if a is not None]
            by_id = {pp.parcel_id: pp for pp in parcels if pp.tenant == tenant}
            report.webhooks[tenant] = _wh.dispatch_alerts(store, tenant, alerts, by_id)
        except Exception as exc:  # noqa: BLE001 - delivery problems never fail a monitoring run
            logger.warning("webhook dispatch failed for %s: %s", tenant, exc)
            report.webhooks[tenant] = {"error": str(exc)[:200]}
    report.seconds = time.time() - t0
    return report


def select_parcels(store: Storage, *, tenant: str = "default", parcel_ids: Optional[list[str]] = None,
                   village: Optional[str] = None) -> list[Parcel]:
    if parcel_ids:
        found = [store.parcels.get(pid) for pid in parcel_ids]
        return [p for p in found if p is not None and p.tenant == tenant]
    return store.parcels.for_tenant(tenant, status="active", village=village, limit=1000)


def main(argv: Optional[list] = None) -> None:  # pragma: no cover - needs Earth Engine
    import json

    ap = argparse.ArgumentParser(description="Parcel State Updater (WP7)")
    ap.add_argument("--as-of", required=True, help="YYYY-MM-DD")
    ap.add_argument("--season", choices=["kharif", "rabi"])
    ap.add_argument("--parcel", action="append", dest="parcels", help="parcel id (repeatable)")
    ap.add_argument("--village")
    ap.add_argument("--tenant", default="default")
    ap.add_argument("--quick", action="store_true", help="skip the 2019-2025 village normal (fewer Earth Engine calls)")
    args = ap.parse_args(argv)

    sitepaths.load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    from fi_platform.storage import storage_from_env

    store = storage_from_env()
    parcels = select_parcels(store, tenant=args.tenant, parcel_ids=args.parcels, village=args.village)
    report = update_parcels(store, parcels, as_of=date.fromisoformat(args.as_of), season=args.season,
                            village_normal=not args.quick)
    print(json.dumps(report.to_dict(), indent=1))


if __name__ == "__main__":  # pragma: no cover
    main()
