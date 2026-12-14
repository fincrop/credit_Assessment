"""One village run: pixel stacks -> per-field records + raster products.

    fields (classified polygons) ──> grid + masks
    Sentinel-2 / Landsat / Sentinel-1 per scene ──> indices, cross-calibration
    field-mean series (clear looks only) ──> Whittaker ──> phenology, curve fit
    weather ──> onset, soil water bucket
    sowing posterior ── crop check ── stage / harvest window
    cohort references ──> stress per clear look ──> persistence, type
    reproductive-window integral ──> district-anchored yield index
    raster products (COG + overlay) from the SAME pixels

Field numbers and maps come from the same pixels, so a field's stressed share
equals the share of its pixels in stressed classes on that date.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from src.raster import indices as ix
from src.raster import knowledge as kn
from src.raster import phenology as ph
from src.raster import products as pr
from src.raster import reference as rf
from src.raster import smooth as sm
from src.raster import sowing as sw
from src.raster import stress as st
from src.raster import yield_index as yi
from src.raster.grid import FieldMask, Grid, field_masks, grid_for
from src.raster.stack import LANDSAT_WEIGHT, SceneStack

logger = logging.getLogger(__name__)

ENGINE_VERSION = "raster_v1"
# Classification answers with no crop name. Such fields can still be monitored
# (sowing, stage, condition, crop group) when the caller includes them.
UNKNOWN_CROPS = {"", "Unknown", "Unclassified", "Abstained", "Insufficient data", "Not requested", "Others"}
# Kharif data starts 1 May: the pre-sowing state (bare soil by optical or radar)
# is seen in May, before the earliest kharif sowing. Nothing earlier is used.
# Kept as the documented default; runs read the start from the Knowledge
# Library (calendar.monitor_start), which holds these same values today.
SEASON_START = {"kharif": (5, 1), "rabi": (9, 15)}
FIELD_CLEAR_MIN = 0.6         # share of a field's pixels clear for its mean to count
PRODUCT_CLEAR_MIN = 0.05      # share of field pixels clear for a dated map to be written
MIN_CLEAR_LOOKS = 6

def _fit_bounds(year: int, season: str, onset: Optional[date], irrigated: bool,
                crop: Optional[str] = None, kb: Optional[kn.EngineKnowledge] = None) -> tuple[date, date]:
    """Days the curve fit may call sowing (pack calendar.sowing_search).

    Rainfed kharif is not searched from April. A canopy that is already up in
    May is weeds, an orchard, or irrigation, and irrigation is allowed only
    when radar saw bare soil and then a canopy before the monsoon.
    """
    return (kb or kn.EngineKnowledge(season)).fit_bounds(crop, year, onset, irrigated)


def _sow_months(crop: str, season: str, kb: Optional[kn.EngineKnowledge] = None) -> tuple[int, int]:
    """Crop sowing months for the season, from the Knowledge Library."""
    return (kb or kn.EngineKnowledge(season)).sow_months(crop, season)


@dataclass
class VillageRequest:
    fields: list[dict]               # field_id, crop, geometry, area_ha, confidence, classification
    year: int
    as_of: date
    season: str = "kharif"
    out_dir: Optional[Path] = None   # raster products; None = no products
    cache_root: Optional[Path] = None
    district_yields: list[dict] = field(default_factory=list)
    sowing_records: dict[str, date] = field(default_factory=dict)   # farmer / client dates
    name: str = ""
    lineage: dict = field(default_factory=dict)
    village_normal: bool = False     # 2019-2025 village normal (extra Earth Engine reductions)
    # P5 (S2): village soil water capacity from the soil map (OpenLandMap texture + Saxton & Rawls),
    # cached per village; replaces the bucket's default AWC when sane. Off by default (parity).
    soil_map: bool = False
    # P5 (S3 + S13): village drought panel (rain deviation, SPI-1/3, dry spell, VCI, soil water, MAI);
    # one CHIRPS pull per village and as-of date, cached. Off by default (parity).
    drought_panel: bool = False
    # P7 (S18): pixel-level boundary check per field (fi_core.boundary) on the Sentinel-2 stack the
    # run already holds; adds records[].boundary_check. Off by default (parity).
    boundary_check: bool = False
    curves: Optional[dict] = None    # reference curves; default: the Knowledge Library's for the zone
    window_start: Optional[date] = None   # first imagery day; None uses the season start
    # Knowledge Library zone (e.g. "GJ-north-saurashtra"). None = the legacy
    # default zone (Marathwada), which reproduces the pre-library constants.
    zone_id: Optional[str] = None
    # Where the village is: {"state", "district", "taluka"} (any may be missing).
    # With a location the Knowledge Library's fallback chain answers, and a
    # place with no pack of its own gets national + generic knowledge, never
    # Marathwada's. Neither zone_id nor location = legacy (Marathwada parity).
    location: dict = field(default_factory=dict)
    # Open-Meteo forecast days (<= 16) used ONLY to project pest / disease risk
    # windows ahead; observations (sowing, stress, yield) never see forecast weather.
    forecast_days: int = 0
    # Farm Monitoring: also return each field's scored looks ("looks" on the record)
    # and the village weather series ("weather"). Off by default, so village runs keep
    # their exact output.
    detail: bool = False
    # Farm Monitoring: fit the crop reference curve's timing and duration to the field's
    # own season (see ADAPT_*). A farmer's date is often the nursery sowing, or land
    # preparation, and a reference curve derived from a season length is only a template;
    # without this, a lone farm is compared with a curve running weeks ahead of it.
    # Off by default, so village runs (which compare against same-crop cohorts) are unchanged.
    adapt_to_field: bool = False
    # Farm Monitoring: fill cloudy Sentinel-2 dates per field (src/raster/impute.py) for the
    # maps and a per-field gap-fill log. Stress, yield and timing keep using real looks only.
    # Off by default, so village runs keep their exact output.
    impute: bool = False


# Field-adapted timing (adapt_to_field): where the crop's canopy may really have started,
# relative to the declared date, and how much longer or shorter its season may run than
# the reference. Generic bounds, not regional values.
ADAPT_EARLY_DAYS = 30
ADAPT_EMERGENCE_DAYS = 10       # sowing to a visible canopy: a field bare on day d was sown after d - this
ADAPT_LATE_DAYS = 90
ADAPT_STRETCHES = (0.8, 0.9, 1.0, 1.1, 1.2, 1.35, 1.5, 1.65, 1.8)
ADAPT_MAX_RMSE = 0.12           # NDVI; a worse fit is not trusted and the declared timing stays
ADAPT_RMSE_TIE = 1.15           # fits within 15% (+0.01 NDVI) of the best count as equally good
ADAPT_RMSE_TIE_ABS = 0.01


@dataclass
class Inputs:
    grid: Grid
    s2: Optional[SceneStack]
    landsat: Optional[SceneStack]
    s1: Optional[SceneStack]
    weather: list                    # WeatherDay list (village level)


def fetch_inputs(req: VillageRequest, start: date, progress: Callable[[str], None]) -> Inputs:
    from src.raster import fetch

    grid = grid_for([f["geometry"] for f in req.fields], pad_m=100)
    root = req.cache_root or fetch.cache_root()
    cache = fetch.cache_dir(root, grid)
    progress(f"Sentinel-2 scenes {start}..{req.as_of} on a {grid.width}x{grid.height} 10 m grid")
    s2 = fetch.fetch_s2(grid, start, req.as_of, cache)
    progress(f"Landsat 8/9 scenes ({s2.n} Sentinel-2 dates kept)")
    ls = fetch.fetch_landsat(grid, start, req.as_of, cache)
    progress("Sentinel-1 radar scenes")
    s1 = fetch.fetch_s1(grid, start, req.as_of, cache)
    progress("Village weather (CHIRPS, ERA5-Land, IMERG, NASA POWER)")
    weather = fetch.fetch_weather(grid, start, req.as_of, cache)
    return Inputs(grid, s2, ls, s1, weather)


# ── field-level series from pixel stacks ────────────────────────────────────
def _labels(grid: Grid, masks: dict[str, FieldMask]) -> tuple[np.ndarray, list[str]]:
    """Label image of each field's statistic pixels (0 = none)."""
    lab = np.zeros(grid.shape, np.int32)
    ids = list(masks)
    for i, fid in enumerate(ids, 1):
        lab[masks[fid].stat_pixels() & (lab == 0)] = i
    return lab, ids


def _field_means(stack_idx: dict[str, np.ndarray], lab: np.ndarray, n: int) -> tuple[dict, np.ndarray]:
    """Per date, per field: mean of each index over clear stat pixels, and clear share."""
    flat = lab.ravel()
    total = np.bincount(flat, minlength=n + 1).astype(float)
    T = next(iter(stack_idx.values())).shape[0]
    means = {k: np.full((T, n), np.nan, np.float32) for k in stack_idx}
    share = np.zeros((T, n), np.float32)
    for t in range(T):
        ref = stack_idx["ndvi"][t].ravel()
        ok = np.isfinite(ref) & (flat > 0)
        cnt = np.bincount(flat[ok], minlength=n + 1).astype(float)
        share[t] = (cnt[1:] / np.maximum(total[1:], 1)).astype(np.float32)
        for k, arr in stack_idx.items():
            v = arr[t].ravel()
            okk = ok & np.isfinite(v)
            s = np.bincount(flat[okk], weights=v[okk], minlength=n + 1)
            c = np.bincount(flat[okk], minlength=n + 1)
            with np.errstate(invalid="ignore", divide="ignore"):
                means[k][t] = (s[1:] / c[1:]).astype(np.float32)
    return means, share


def _radar_fields(s1: Optional[SceneStack], lab: np.ndarray, n: int):
    """Field-mean VH and VV (dB of the linear mean) on every Sentinel-1 look.

    Orbits are merged: the cross-ratio (VH - VV) that the bare / canopy
    signatures rely on cancels most of the incidence-angle difference.
    Returns (dates, vh (R, N), vv (R, N), tracks); a track is "<pass> <relative orbit>".
    """
    if s1 is None or not s1.n:
        return [], np.zeros((0, n), np.float32), np.zeros((0, n), np.float32), []
    flat = lab.ravel()
    out_vh, out_vv = [], []
    for t in range(s1.n):
        row = []
        for band in ("VH", "VV"):
            v = s1.bands[band][t].ravel()
            ok = np.isfinite(v) & (v > 0) & (flat > 0)
            sm = np.bincount(flat[ok], weights=v[ok], minlength=n + 1)
            cn = np.bincount(flat[ok], minlength=n + 1)
            with np.errstate(invalid="ignore", divide="ignore"):
                row.append((10 * np.log10(sm[1:] / cn[1:])).astype(np.float32))
        out_vh.append(row[0])
        out_vv.append(row[1])
    order = sorted(range(s1.n), key=lambda i: s1.dates[i])
    meta = s1.meta or [{}] * s1.n
    tracks = [f"{(meta[i] or {}).get('pass', '?')} {(meta[i] or {}).get('relative_orbit', '?')}" for i in order]
    return ([s1.dates[i] for i in order], np.stack(out_vh)[order], np.stack(out_vv)[order], tracks)


def _stage(crop: str, das: Optional[int], stretch: float, curve: rf.CropCurve, harvested: bool,
           bands: Optional[tuple] = None, season_length: Optional[float] = None) -> str:
    """Stage name from the pack's stage bands (tau = DAS / season length)."""
    if harvested:
        return "harvested"
    if das is None:
        return "unknown"
    if das < 0:
        return "pre-sowing"
    tau = min(das / max((season_length or curve.season_days) * stretch, 1.0), 1.0)
    if bands is None:
        return kn.fallback_stage(crop, tau)
    if tau <= 0:
        return "pre-emergence"
    for lo, hi, name in bands:
        if lo <= tau < hi:
            return name
    return bands[-1][2]


def _tmean_by_day(weather) -> dict:
    """Daily mean temperature (Tmax + Tmin) / 2 by date, for growing degree days."""
    out = {}
    for w in weather or ():
        if w.tmax is not None and w.tmin is not None and np.isfinite(w.tmax) and np.isfinite(w.tmin):
            out[w.date] = (float(w.tmax) + float(w.tmin)) / 2.0
    return out


GDD_MAX_MISSING = 0.10     # share of days without temperature before the GDD clock gives up


def gdd_since(tmean_by_day: dict, base: float, sow: date, day: date) -> Optional[float]:
    """Growing degree days from sowing to ``day`` (sum of max(0, Tmean - base)), or None when
    more than GDD_MAX_MISSING of the days have no temperature."""
    n = (day - sow).days
    if n < 0:
        return None
    total, missing = 0.0, 0
    for k in range(n + 1):
        t = tmean_by_day.get(sow + timedelta(days=k))
        if t is None:
            missing += 1
        else:
            total += max(0.0, t - base)
    return None if missing > GDD_MAX_MISSING * (n + 1) else total


def _crop_stage(kb: kn.EngineKnowledge, crop: str, sow: Optional[date], day: date, stretch: float,
                curve: rf.CropCurve, harvested: bool, tmean_by_day: Optional[dict] = None) -> str:
    """The crop's stage on ``day``.

    Agronomic stages follow the crop's own clock (the pack's ``das_bands``, scaled
    by the field's fitted stretch), not the NDVI curve's season length. A
    multi-pick crop (cotton) is ``picking`` from the first expected pick to the
    end of its harvest window, and only ``harvested`` after it: an NDVI drop
    between picks is defoliation or picking, not the end of the season.
    """
    if sow is None:
        return "unknown"
    das = (day - sow).days
    if das < 0:
        return "pre-sowing"
    rule = kb.harvest_rule(crop) or {}
    multi = rule.get("kind") == "multi_pick"
    if multi:
        window = kn.harvest_window(rule, sow, stretch, curve, kb.season_length(crop))
        if day > date.fromisoformat(window["end"]):
            return "harvested"
        if day >= date.fromisoformat(window["start"]):
            return "picking"
    elif harvested:
        return "harvested"
    # S6: a pack may put the crop on a thermal clock (stages.clock = gdd with gdd_bands).
    # Without enough temperature days it falls back to the day-count bands below.
    if tmean_by_day and kb.stage_clock(crop) == "gdd" and kb.base_temp(crop) is not None:
        g = gdd_since(tmean_by_day, kb.base_temp(crop), sow, day)
        gbands = kb.gdd_bands(crop)
        if g is not None and gbands:
            for lo, hi, name in gbands:
                if lo <= g < hi:
                    return name
            return gbands[-1][2]
    bands = kb.stage_das_bands(crop)
    if bands:
        eff = das / max(stretch, 0.5)
        for lo, hi, name in bands:
            if lo <= eff < hi:
                return name
        return bands[-1][2]
    return _stage(crop, das, stretch, curve, harvested and not multi, kb.stage_bands(crop),
                  kb.season_length(crop))


def _expected_senescence_das(kb: kn.EngineKnowledge, crop: str) -> Optional[int]:
    """When a falling canopy becomes expected for a multi-pick crop: boll opening (from the
    pack's ``das_bands``), else its first pick. None for other crops (the curve decides)."""
    rule = kb.harvest_rule(crop) or {}
    if rule.get("kind") != "multi_pick":
        return None
    for lo, _hi, name in kb.stage_das_bands(crop) or ():
        if name == "boll_opening":
            return int(lo)
    return int(rule["first_pick_das"]) if rule.get("first_pick_das") else None


RECORD_RISE_MIN = 0.25   # NDVI rise from the declared sowing to the peak that shows a crop cycle


def _sowing_evidence(cues: list, blind, radar_ev: Optional[dict], onset, curve, irrigated: bool) -> dict:
    """What the satellite and rain said about sowing, kept even when a farm record sets the date
    (S9): every cue with its implied sowing date and spread, the satellite-only estimate, and the
    radar looks per orbit track. Shown in the console's sowing popover and used by the radar check."""
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    used = set(blind.sources or [])
    out = {
        "onset": {"date": iso(onset.date), "note": onset.note},
        "regime": "irrigated_evidence" if irrigated else "rainfed",
        "cues": [{"family": c.family, "sowing": iso(c.date), "sigma_days": round(float(c.sigma), 1),
                  "used": c.family in used, "detail": c.detail} for c in cues],
        "satellite_only": blind.to_dict(),
        "radar": None,
    }
    if radar_ev is not None:
        lag = sw.radar_lag(curve)
        out["radar"] = {
            "looks": radar_ev["looks"], "median_revisit_days": radar_ev["median_revisit_days"],
            "emergence": iso(radar_ev["date"]), "previous_look": iso(radar_ev["previous_look"]),
            "crossing": iso(radar_ev.get("crossing")),
            "gap_days": radar_ev["gap_days"], "lag_days": lag,
            "tracks": [{"track": t["track"], "looks": t["looks"], "emergence": iso(t["emergence"])}
                       for t in radar_ev["tracks"]],
        }
    return out


def _rise_after_record(days: list, ndvi: np.ndarray, sow: date, peak_i: int) -> bool:
    """True when the smoothed canopy peaks after the declared sowing, at least
    RECORD_RISE_MIN above its value on that date."""
    if peak_i < 0 or not days or sow < days[0] or sow > days[-1]:
        return False
    k = (sow - days[0]).days
    if peak_i <= k or not (np.isfinite(ndvi[k]) and np.isfinite(ndvi[peak_i])):
        return False
    return float(ndvi[peak_i] - ndvi[k]) >= RECORD_RISE_MIN


def _harvest_window(crop: str, sow: date, stretch: float, curve: rf.CropCurve,
                    kb: Optional[kn.EngineKnowledge] = None) -> dict:
    """Harvest window from the pack's harvest rule (single, or multi-pick such
    as rainfed Marathwada cotton picked October to January)."""
    kb = kb or kn.EngineKnowledge("kharif")
    return kn.harvest_window(kb.harvest_rule(crop), sow, stretch, curve, kb.season_length(crop))


def _multi_pick_note(kb: Optional[kn.EngineKnowledge], crop: str) -> str:
    """Display note for a multi-pick crop, written in the pack (zone-specific months)."""
    rule = (kb or kn.EngineKnowledge("kharif")).harvest_rule(crop) or {}
    return rule.get("note", "") if rule.get("kind") == "multi_pick" else ""


def run(req: VillageRequest, inputs: Optional[Inputs] = None,
        progress: Callable[[str], None] = lambda m: logger.info(m)) -> dict:
    y = req.year
    kb = kn.EngineKnowledge(req.season, req.zone_id, req.location)
    run_crops = {str(f.get("crop") or "") for f in req.fields}
    start = req.window_start or date(y, *kb.monitor_start(run_crops))
    if inputs is None:
        inputs = fetch_inputs(req, start, progress)
    grid = inputs.grid
    masks = field_masks(grid, [{"field_id": f["field_id"], "geometry": f["geometry"]} for f in req.fields])
    lab, ids = _labels(grid, masks)
    n = len(ids)
    by_id = {str(f["field_id"]): f for f in req.fields}
    days = sm.daily_axis(start, req.as_of)
    curves_lib = req.curves or kb.curves(run_crops)
    # A curve derived from season length is good enough to date and stage the
    # crop it was made for, not to overrule another crop's name.
    checked_curves = {k: c for k, c in curves_lib.items() if c.source != kn.DERIVED_CURVE_SOURCE}
    groups = kb.groups(curves_lib)
    group_of = {c: g for g, cs in groups.items() for c in cs}
    group_names = kb.group_names(req.fields, groups)

    progress("Indices and Landsat cross-calibration")
    s2_idx = ix.s2_indices(inputs.s2) if inputs.s2 is not None and inputs.s2.n else {}
    ls_idx = ix.landsat_indices(inputs.landsat) if inputs.landsat is not None and inputs.landsat.n else {}
    cal = {}
    if s2_idx and ls_idx:
        cal = ix.fit_cross_calibration(inputs.s2.dates, s2_idx, inputs.landsat.dates, ls_idx)
        ls_idx = ix.apply_calibration(ls_idx, cal)

    progress("Field series from clear looks")
    s2_means, s2_share = _field_means(s2_idx, lab, n) if s2_idx else ({}, np.zeros((0, n)))
    ls_means, ls_share = _field_means(ls_idx, lab, n) if ls_idx else ({}, np.zeros((0, n)))
    obs_dates = list(inputs.s2.dates if s2_idx else []) + list(inputs.landsat.dates if ls_idx else [])
    w_s2 = (s2_share >= FIELD_CLEAR_MIN).astype(np.float32)
    w_ls = (ls_share >= FIELD_CLEAR_MIN).astype(np.float32) * LANDSAT_WEIGHT
    W = np.concatenate([w_s2, w_ls]) if len(obs_dates) else np.zeros((0, n), np.float32)

    def stacked(name: str) -> np.ndarray:
        a = s2_means.get(name, np.full((len(w_s2), n), np.nan, np.float32))
        b = ls_means.get(name, np.full((len(w_ls), n), np.nan, np.float32))
        return np.concatenate([a, b]) if len(obs_dates) else np.zeros((0, n), np.float32)

    order = sorted(range(len(obs_dates)), key=lambda i: obs_dates[i])
    od = [obs_dates[i] for i in order]
    W = W[order]
    series = {k: stacked(k)[order] for k in ("ndvi", "ndre", "ndmi")}
    smooth = {k: sm.smooth_series(od, np.where(W > 0, v, np.nan), W, start, req.as_of)
              for k, v in series.items()}
    sar_ref = sw.load_sar_reference()
    r_dates, r_vh, r_vv, r_tracks = _radar_fields(inputs.s1, lab, n)
    r_cr = r_vh - r_vv
    r_bare = sw.radar_bare(r_vh, r_cr, sar_ref) if len(r_dates) else None
    pheno = ph.detect(days, smooth["ndvi"], od, series["ndvi"], W, kb.peak_search_start(run_crops, y),
                      radar_dates=r_dates, radar_bare=r_bare, harvest_from_looks=not kb.legacy)
    support = np.zeros((len(days), n), np.float32)
    for t, d in enumerate(od):
        k = (d - start).days
        sel = W[t] > 0
        support[max(0, k - 5):k + 6, sel] = 1.0

    progress("Monsoon onset and soil water")
    rain = {w.date: float(w.rain_p50) for w in inputs.weather}
    et0 = {w.date: float(w.et0) for w in inputs.weather}
    onset_rule, onset_anchored, onset_source = kb.onset(run_crops)
    onset = sw.monsoon_onset(rain, y, onset_rule)
    # Sowing follows onset only where the pack says so (rainfed kharif). In
    # other seasons onset is still reported but does not shape the prior.
    sow_onset = onset if onset_anchored else sw.Onset(
        None, onset.cumulative_mm, [], "onset not used: sowing this season does not follow the monsoon")
    wb = kb.water_balance()                          # place knowledge: AWC and Kc (site/water_balance.yaml)
    if req.soil_map:                                 # S2: the village's own soil, when the soil map answers
        from src.raster import fetch, soil
        s = soil.village_awc(grid, fetch.cache_dir(req.cache_root or fetch.cache_root(), grid))
        if s is not None:
            wb = {**wb, "awc_mm": s["awc_mm"], "scope": "soil_map", "source": s["source"], "status": "data",
                  "note": "Village cropland median, 0-100 cm, OpenLandMap texture with Saxton & Rawls (2006)"}
    fluxes = st.water_balance_fluxes(rain, et0, start, req.as_of, awc_mm=wb["awc_mm"], kc=wb["kc"])
    bucket = {d: f["frac"] for d, f in fluxes.items()}
    tmean_days = _tmean_by_day(inputs.weather)      # S6 thermal stage clock (only for packs with clock: gdd)

    progress(f"Sowing, crop check and stage for {n} fields")
    recs: dict[str, dict] = {}
    fcurves: list[st.FieldCurve] = []
    risk_inputs: dict[str, tuple] = {}     # field -> (crop, sowing, stretch, curve, harvest day)
    for j, fid in enumerate(ids):
        f = by_id[fid]
        crop = f["crop"]
        unknown = crop in UNKNOWN_CROPS
        m = masks[fid]
        z = smooth["ndvi"][:, j]
        # After an observed harvest the curve belongs to the NEXT crop (2023
        # Marathwada soybean fields green again with a rabi crop from December).
        # Fits stop 15 days after harvest so that regrowth never reads as this
        # crop's season.
        sup = support[:, j].copy()
        if pheno.harvest_i[j] >= 0 and pheno.peak_final[j]:
            sup[pheno.harvest_i[j] + 15:] = 0.0
        rec: dict = {
            "field_id": fid, "crop": crop, "area_ha": round(m.area_ha, 4),
            "n_pixels": m.n_full, "n_interior_pixels": m.n_interior,
            "pixel_basis": m.pixel_basis, "low_resolution": m.low_resolution,
            "n_clear_looks": int((W[:, j] > 0).sum()),
            "last_clear_observation": max((d for d, w in zip(od, W[:, j]) if w > 0), default=None),
            "classification": f.get("classification") or {}, "qa_flags": [],
        }
        if rec["last_clear_observation"]:
            rec["last_clear_observation"] = rec["last_clear_observation"].isoformat()
        status = int(pheno.status[j])
        # Farm Monitoring with the farmer's sowing date: the green-up need not be dated from a
        # bare-soil look -- the record dates it. A field never seen bare before sowing (weeds or
        # residue keep NDVI above BARE_NDVI) still has a crop cycle when its canopy clearly rises
        # after the declared date. Village runs (no adapt_to_field) keep the strict rule.
        if (status == ph.STATUS_GREEN_AT_START and req.adapt_to_field and fid in req.sowing_records
                and _rise_after_record(days, smooth["ndvi"][:, j], req.sowing_records[fid], int(pheno.peak_i[j]))):
            status = ph.STATUS_OK
            rec["qa_flags"].append("green_up_dated_by_farm_record")
        rec["phenology_status"] = {0: "ok", 1: "green_at_start", 2: "no_cycle", 3: "no_data"}[status]
        if rec["n_clear_looks"] < MIN_CLEAR_LOOKS:
            rec["qa_flags"].append("few_clear_looks")
        if m.pixel_basis == "full":
            rec["qa_flags"].append("edge_pixels_in_statistics")

        radar_cue = None
        radar_ev = None
        if len(r_dates):
            # S9: the cue's spread grows with the gap between the look before emergence and
            # the first canopy look (12-day revisit per track in 2026; ~6 days where two overlap).
            radar_ev = sw.radar_emergence_detail(r_dates, r_vh[:, j], r_cr[:, j], sar_ref, r_tracks)
            if radar_ev["date"] is not None:
                # Located runs date the cue at the middle of the gap before the first canopy look
                # and widen it with the gap (P8 check, Rajula groundnut: first-look dating ran
                # ~10 days late on a 12-day revisit). The no-location legacy path keeps the first
                # canopy look and the fixed spread (Marathwada parity).
                radar_cue = (radar_ev["date"] if kb.legacy else radar_ev["crossing"],
                             "VH and cross-ratio vs bare-soil reference",
                             sw.RADAR_SIGMA if kb.legacy else sw.radar_cue_sigma(radar_ev["gap_days"]))
        # Optical green-up before the monsoon is not irrigation. Radar has to
        # have seen bare soil and then a canopy, and that canopy has to be up
        # well before onset.
        irrigated = bool(
            radar_cue is not None and sow_onset.date
            and radar_cue[0] < sow_onset.date - timedelta(days=10)
        )
        fit_lo, fit_hi = kb.fit_bounds(crop, y, sow_onset.date, irrigated)
        cls_in = f.get("classification") or {}
        if isinstance(f.get("confidence"), (int, float)):
            rec["confidence"] = round(float(f["confidence"]), 4)
            rec["confidence_basis"] = "model"
        elif isinstance(cls_in.get("p_top1"), (int, float)):
            rec["confidence"] = round(float(cls_in["p_top1"]), 4)
            rec["confidence_basis"] = "model"

        evidence: dict[str, dict] = {}          # crop reference -> sowing evidence (S9)

        def _sowing_for(name: str, crv) -> tuple:
            """Cues and posterior under one crop's reference and lags."""
            cues: list[sw.SowingCue] = []
            ft = None
            mo = kb.sow_months(name, req.season)
            lo = date(y, mo[0], 1) - timedelta(days=15)
            # A window whose last month is earlier than its first (Nov-Jan) ends next year.
            hi = date(y if mo[1] >= mo[0] else y + 1, min(mo[1] + 1, 12), 15)
            if not irrigated:
                lo, hi = max(lo, fit_lo), min(hi, fit_hi)
            if status == ph.STATUS_OK and crv is not None:
                ft = rf.fit_curve(days, z, sup, crv, lo, hi)
                if ft is not None:
                    sigma = sw.OPTICAL_FIT_SIGMA if ft.rise_observed else 2.2 * sw.OPTICAL_FIT_SIGMA
                    cues.append(sw.SowingCue("optical_fit", ft.sowing, sigma,
                                             f"rmse {ft.rmse:.3f}, rise seen {ft.rise_support:.0%}"))
                elif pheno.sos_i[j] >= 0:
                    gap = max(int(pheno.sos_gap[j]), 0)
                    cues.append(sw.SowingCue(
                        "optical_sos",
                        days[pheno.sos_i[j]] - timedelta(days=kb.optical_sos_lag(name)),
                        sw.OPTICAL_SOS_SIGMA + 0.3 * max(0, gap - 10)))
            if radar_cue is not None:
                cues.append(sw.SowingCue("radar", radar_cue[0] - timedelta(days=sw.radar_lag(crv)),
                                         radar_cue[2], radar_cue[1]))
            blind = sw.estimate(name, mo, y, sow_onset, cues, irrigated=irrigated, window_start=start,
                                axis=kb.sowing_axis(y), lag_max=onset_rule.rainfed_lag_max_days,
                                prior_floor=onset_rule.prior_floor)
            if fid in req.sowing_records:
                d = req.sowing_records[fid]
                res = sw.SowingResult("provided", d, d - timedelta(days=2), d + timedelta(days=2),
                                      ["farm_record"], "record", sow_onset.date, "Sowing date from the farm record.")
            else:
                res = blind
            evidence[name] = _sowing_evidence(cues, blind, radar_ev, sow_onset, crv, irrigated)
            return res, ft, lo, hi

        # Crop group: decidable in season even where the crop name is not.
        # The search starts at the monsoon, not in April.
        # For a claimed multi-pick crop (cotton) compare curves only up to the pack's
        # check horizon: after boll opening the canopy follows rain and picking
        # (rainfed cotton senesces in Oct-Nov), which does not tell crops apart.
        sup_check, check_cap = sup, None
        horizon = None if unknown else kb.check_until_das(crop)
        if horizon and crop in curves_lib and status == ph.STATUS_OK:
            # Measured from the claimed crop's own fitted sowing, scaled by its stretch.
            f0 = rf.fit_curve(days, z, sup, curves_lib[crop], fit_lo, fit_hi)
            if f0 is not None:
                check_cap = f0.sowing + timedelta(days=int(round(horizon * f0.stretch)))
                if check_cap < req.as_of:
                    sup_check = sup.copy()
                    sup_check[np.array([d > check_cap for d in days])] = 0.0
        group = None
        if status == ph.STATUS_OK:
            group = rf.crop_group(days, z, sup_check, curves_lib, fit_lo, fit_hi, req.as_of, groups=groups)
        rec["crop_group"] = group

        # The classifier often prints Others for a cotton or soybean field
        # (it leaned Onion, Banana, or Grapes). When the canopy matches the
        # cotton or soybean reference and not the other group, use that name.
        # Fallow, a field already green on 1 May, and an undecided curve stay unnamed.
        named = rf.local_kharif_name(group, group_names) if unknown and status == ph.STATUS_OK else None
        if named:
            crop = named["crop"]
            unknown = False
            rec["crop"] = crop
            rec["confidence"] = named["confidence"]
            rec["confidence_basis"] = "reference_curve"
            rec["reference_note"] = named["note"]
            rec["qa_flags"].append("named_from_reference")
            kept = dict(rec["classification"])
            kept["status"] = "reference"
            kept["reference_crop"] = crop
            rec["classification"] = kept

        curve = None if unknown else curves_lib.get(crop)
        stage_crop, stage_curve = crop, curve
        if unknown:
            # Still no name. Sowing can be estimated for the group, but yield
            # and a crop stage are not claimed.
            bc = (group or {}).get("best_crop_curve")
            if bc and bc in curves_lib:
                sres, fit, sow_from, sow_to = _sowing_for(bc, curves_lib[bc])
                stage_crop, stage_curve = bc, curves_lib[bc]
            else:
                sres, fit, sow_from, sow_to = _sowing_for("Unknown", None)
            rec["qa_flags"].append("crop_unknown")
        else:
            sres, fit, sow_from, sow_to = _sowing_for(crop, curve)

        # Crop check against reference curves
        check = None
        if not unknown and status == ph.STATUS_OK and fit is not None:
            check_lib = {**checked_curves, crop: curves_lib[crop]} if crop in curves_lib else checked_curves
            check = rf.crop_check(days, z, sup_check, crop, check_lib, sow_from, sow_to,
                                  min(req.as_of, check_cap) if check_cap else req.as_of)
            # Inside one crop group (soybean, bajra, groundnut, maize ...) 10 m curves are
            # near-identical: a better fit there is a candidate, not grounds to overrule the
            # stated crop. Disputes across groups (soybean labelled cotton) still stand.
            same_group = group_of.get(crop)
            if check.get("disagrees") and same_group and same_group == group_of.get(check.get("best_alternative")):
                check["disagrees"] = False
                check["same_group"] = same_group
                rec["qa_flags"].append("alternative_in_same_crop_group")
            rec["phenology_check"] = {k: v for k, v in check.items() if k != "fits"}
            if check.get("disagrees"):
                rec["qa_flags"].append("phenology_disagrees_with_class")
                # Dates under the claimed crop's curve would be wrong twice over
                # (cotton lags on a soybean field). Re-estimate under the best
                # alternative and say so; the crop name itself is not changed.
                alt = check["best_alternative"]
                alt_res, alt_fit, _, _ = _sowing_for(alt, curves_lib.get(alt))
                if alt_res.date or alt_res.p10:
                    sres, fit = alt_res, alt_fit
                    stage_crop, stage_curve = alt, curves_lib.get(alt)
                    sres.note = (f"Estimated with the {alt} reference: the phenology check disputes "
                                 f"{crop}. " + sres.note)
        rec["sowing"] = sres.to_dict()
        rec["sowing_evidence"] = evidence.get(stage_crop) or evidence.get(crop) or next(iter(evidence.values()), None)
        sow = sres.date or (sres.p10 + (sres.p90 - sres.p10) / 2 if sres.p10 and sres.p90 else None)
        stretch = fit.stretch if fit is not None else 1.0
        das = (req.as_of - sow).days if sow else None
        if req.adapt_to_field and sow and stage_curve is not None and status == ph.STATUS_OK:
            adapted = _adapt_timing(days, z, sup, stage_curve, sow, req.as_of,
                                    bare_until=_last_bare_look(od, series["ndvi"][:, j], W[:, j], days[pheno.peak_i[j]]))
            rec["sowing_model"] = adapted
            if adapted.get("used"):
                sow = date.fromisoformat(adapted["date"])
                stretch = adapted["stretch"]
        # A multi-pick crop (cotton) is not "harvested" before its first pick:
        # an early NDVI dip is defoliation or stress, not the end of the season.
        hrule = kb.harvest_rule(stage_crop) or {}
        multi_pick = hrule.get("kind") == "multi_pick"
        # A multi-pick crop (cotton) is not "harvested" when its NDVI falls: picking
        # runs for months. Its end comes from the pick schedule (see _crop_stage).
        harvested = bool(pheno.harvest_i[j] >= 0 and pheno.peak_final[j] and not multi_pick)
        rec["das"] = das
        stage = (_crop_stage(kb, stage_crop, sow, req.as_of, stretch, stage_curve, harvested, tmean_days)
                 if stage_curve else "unknown")
        if multi_pick and sow is not None:
            harvested = stage == "harvested"
        if unknown:
            rec["stage"] = "crop_unknown"
            rec["stage_if_alternative"] = {"crop": f"{(group or {}).get('best_group')} ({stage_crop} curve)",
                                           "stage": stage}
        elif stage_crop != crop:
            rec["stage"] = "disputed"
            rec["stage_if_alternative"] = {"crop": stage_crop, "stage": stage}
        else:
            rec["stage"] = stage
        rec["harvest"] = {"observed": harvested,
                          "date": days[pheno.harvest_i[j]].isoformat() if harvested else None}
        if sow and stage_curve is not None:
            rec["harvest"]["window"] = _harvest_window(stage_crop, sow, stretch, stage_curve, kb)
            if harvested and not multi_pick and not kb.legacy:
                # Seen beats expected: once the canopy is seen gone, the window is that
                # date, between the last clear look before it and the look itself.
                seen = days[pheno.harvest_i[j]]
                before = [d for d, w in zip(od, W[:, j]) if w > 0 and d < seen]
                rec["harvest"]["window"] = {"kind": "single", "basis": "observed",
                                            "start": (max(before) if before else seen).isoformat(),
                                            "end": seen.isoformat()}
            if multi_pick:
                picks = kn.pick_schedule(hrule, sow, stretch, req.as_of)
                rec["harvest"]["picks"] = picks
                rec["harvest"]["picks_done_or_due"] = sum(1 for p in picks if p["status"] != "upcoming")
                rec["harvest"]["in_season"] = stage == "picking"
        rec["peak"] = days[pheno.peak_i[j]].isoformat() if status == ph.STATUS_OK else None
        rec["status"] = _record_status(rec)
        recs[fid] = rec
        if sow and stage_curve is not None and not unknown and stage_crop == crop:
            risk_inputs[fid] = (crop, sow, stretch, stage_curve,
                                days[pheno.harvest_i[j]] if harvested else None)
        sig = ((sres.p90 - sres.p10).days / 2.56) if sres.p10 and sres.p90 else 0.0
        # A field whose curve disputes its label must not shape that crop's
        # stress reference (113 such "cotton" fields on Dhaswadi 2026 would
        # pull the cotton cohort toward a short-season curve).
        if unknown:
            # Only a DECIDED group is a cohort; an undecided field would mix
            # short- and long-season curves into the reference.
            decided = (group or {}).get("group")
            cohort_crop = f"group:{decided}" if decided else "group:undecided"
        elif "phenology_disagrees_with_class" in rec["qa_flags"]:
            cohort_crop = f"{crop}|disputed"
        else:
            cohort_crop = crop
        fcurves.append(st.FieldCurve(fid, cohort_crop, sow if sres.status in ("estimated", "provided") else None,
                                     days, {k: smooth[k][:, j] for k in smooth}, sowing_sigma=sig,
                                     stretch=stretch if (rec.get("sowing_model") or {}).get("used") else 1.0))

    progress("Stress against same-crop cohorts")
    curve_by_id = {c.field_id: c for c in fcurves}
    bank = st.ReferenceBank(fcurves, fallbacks=curves_lib)
    s2_dates = inputs.s2.dates if s2_idx else []
    pixel_ndvi = {}
    for j, fid in enumerate(ids):
        pix = masks[fid].stat_pixels()
        pixel_ndvi[fid] = [s2_idx["ndvi"][t][pix] for t in range(len(s2_dates))] if s2_idx else []
    for j, fid in enumerate(ids):
        rec = recs[fid]
        target = curve_by_id[fid]
        if target.sowing is None or rec["phenology_status"] != "ok":
            rec["stress"] = {"status": "condition_unavailable",
                             "reason": "no sowing date or no crop cycle"}
            rec["stress_looks"] = []
            continue
        if target.crop == "group:undecided":
            rec["stress"] = {"status": "condition_unavailable",
                             "reason": "crop and crop group not yet known; no comparable fields"}
            rec["stress_looks"] = []
            continue
        ref = bank.get(target)
        looks = []
        for t, d in enumerate(s2_dates):
            if s2_share[t, j] < FIELD_CLEAR_MIN:
                continue
            mnd = s2_idx["mndwi"][t][masks[fid].stat_pixels()]
            mnd = mnd[np.isfinite(mnd)]
            looks.append(st.Look(
                d, float(s2_means["ndvi"][t, j]), float(s2_means["ndre"][t, j]), float(s2_means["ndmi"][t, j]),
                pixel_ndvi[fid][t], float((mnd > 0).mean()) if len(mnd) else 0.0,
                sum(rain.get(d - timedelta(days=k), 0.0) for k in range(3)), bucket.get(d),
            ))
        base_crop = target.crop.split("|")[0]
        sen_das = int(curves_lib[base_crop].t_fall - 15) if base_crop in curves_lib else None
        if sen_das is not None and target.stretch != 1.0:
            sen_das = int(round((curves_lib[base_crop].t_fall - 15) * target.stretch))
        open_das = _expected_senescence_das(kb, base_crop)
        if open_das is not None:
            sen_das = min(sen_das, open_das) if sen_das is not None else open_das
        looks_scored = st.score_looks(target, looks, ref, sen_das)
        rec["stress_looks"] = looks_scored
        rec["stress"] = st.summarise(looks_scored)
        rec["stress"]["reference_fields"] = ref.n_fields

    progress("Yield index")
    for crop in sorted({r["crop"] for r in recs.values()}):
        if crop in UNKNOWN_CROPS:
            for r in recs.values():
                if r["crop"] == crop:
                    r["yield"] = {"basis": "withheld", "note": "No crop name; yield needs a named crop."}
            continue
        members = [fid for fid, r in recs.items() if r["crop"] == crop and curve_by_id[fid].sowing]
        window, _ = kb.yield_window(crop)             # pack yield_prior.reproductive_das
        ints = {}
        for fid in members:
            c = curve_by_id[fid]
            ints[fid] = yi.canopy_integral(days, c.values["ndvi"], c.sowing, crop, req.as_of,
                                           reference_value=lambda das, cc=curves_lib.get(crop): (
                                               float(cc.value(np.array([das]))[0]) if cc else np.nan),
                                           window=window)
        district = yi.district_yield(req.district_yields, crop)
        peers = [v[0] for v in ints.values()]
        for fid in members:
            r = recs[fid]
            if "phenology_disagrees_with_class" in r["qa_flags"]:
                r["yield"] = {"basis": "withheld", "note": "Crop disputed by the phenology check."}
                continue
            sev = (r.get("stress") or {}).get("severity_index") or 0.0
            r["yield"] = yi.estimate(ints[fid][0], ints[fid][1],
                                     [v[0] for k, v in ints.items() if k != fid], sev, district)
            if (req.adapt_to_field and r["yield"].get("basis") == "insufficient_peers"
                    and (r.get("sowing_model") or {}).get("used") and crop in curves_lib):
                c, cc = curve_by_id[fid], curves_lib[crop]
                r["yield"] = yi.reference_estimate(
                    days, c.values["ndvi"], c.sowing, crop, req.as_of,
                    lambda das, cc=cc, s=c.stretch: float(cc.value(np.array([das / s]))[0]),
                    c.stretch, sev, district, window=window)
        # S7: radiation-use line beside the anchored index (not on the legacy no-location path).
        ru = None if kb.legacy else kb.radiation_use(crop)
        if ru is not None and crop in curves_lib:
            par_by_day = {w.date: float(w.par) for w in inputs.weather}
            casa_w = {d: 0.5 + 0.5 * min(1.0, f["aet"] / f["demand"]) for d, f in fluxes.items()
                      if f.get("demand", 0) > 0}
            for fid in members:
                r = recs[fid]
                if "yield" in r and r["yield"].get("basis") == "withheld":
                    continue
                c, cc = curve_by_id[fid], curves_lib[crop]
                hv_rec = r.get("harvest") or {}
                hv = hv_rec.get("date") if hv_rec.get("observed") else None
                rue = yi.rue_estimate(
                    days, c.values["ndvi"], c.sowing, req.as_of, par_by_day,
                    lambda das, cc=cc, s=c.stretch: float(cc.value(np.array([das / s]))[0]),
                    cc.season_days * c.stretch, ru["rue"], ru["harvest_index"], ru["product"],
                    harvest_day=date.fromisoformat(hv) if isinstance(hv, str) else None,
                    water_by_day=None if (r.get("sowing") or {}).get("regime") == "irrigated_evidence" else casa_w)
                rue["knowledge"] = {"scope": ru["scope"], "status": ru["status"]}
                y_rec = r.setdefault("yield", {"basis": "insufficient_peers", "yield_index": None, "yield_t_ha": None})
                y_rec["radiation_use"] = rue
                comb = yi.combine(y_rec, rue)
                if comb:
                    y_rec["combined"] = comb
        for fid, r in recs.items():
            if r["crop"] == crop and "yield" not in r:
                r["yield"] = {"basis": "withheld", "note": "No sowing date, so no reproductive window."}

    village_condition = None
    if req.village_normal:
        from src.raster import village_normal as vn
        yrs = vn.past_years(y)
        progress(f"Village multi-year normal ({yrs[0]}-{yrs[-1]})")
        # Rabi (S4): the season is aligned on its sowing-window start, the earliest rabi
        # sowing month among this run's crops (packs); kharif stays on monsoon onset.
        rabi_month = None
        if req.season == "rabi":
            months = [kb.sow_months(c, "rabi")[0] for c in run_crops if c not in UNKNOWN_CROPS]
            if months:
                rabi_month = min(months, key=lambda m: (m < 8, m))       # Aug-Dec before Jan-Jul
        anchor = vn.rabi_anchor(y, rabi_month) if rabi_month else onset.date
        cur = {}
        d = date(y, *vn.RABI_START) if rabi_month else date(y, 5, 1)
        while d <= req.as_of:
            k = (d - start).days + 5
            if 0 <= k < len(days):
                vals = smooth["ndvi"][k]
                vals = vals[np.isfinite(vals)]
                if len(vals):
                    cur[d] = float(np.median(vals))
            d += timedelta(days=vn.BIN_DAYS)
        try:
            village_condition = vn.compute(grid, cur, anchor, rule=onset_rule, season=req.season,
                                           rabi_sow_month=rabi_month, run_year=y)
        except Exception as exc:  # noqa: BLE001
            village_condition = {"status": "unavailable", "reason": str(exc)[:200]}

    imputation = None
    if req.impute and s2_idx:
        progress("Cloud gap filling")
        imputation = _impute(req, inputs, masks, ids, s2_idx, recs, curve_by_id, curves_lib, od, series, W,
                             (r_dates, r_vh, r_vv))

    products = None
    if req.out_dir is not None:
        progress("Raster products")
        products = _write_products(req, inputs, masks, lab, ids, s2_idx, s2_share, recs, curve_by_id, bank,
                                   imputation)

    doc = _document(req, recs, masks, onset, cal, products, inputs, curves_lib, kb)
    doc["village_condition"] = village_condition
    if req.boundary_check:
        from src.raster import boundary_adapter
        progress("Boundary checks")
        checks = boundary_adapter.check_fields(grid, masks, list(inputs.s2.dates) if s2_idx else [],
                                               s2_idx.get("ndvi") if s2_idx else None, recs, req.as_of)
        for r in doc["records"]:
            r["boundary_check"] = checks.get(str(r["field_id"]))
    if req.drought_panel:
        from src.raster import fetch, village_drought as vd
        progress("Village drought indicators")
        hist = vd.rain_history(grid, start, req.as_of, fetch.cache_dir(req.cache_root or fetch.cache_root(), grid))
        doc["drought"] = vd.panel(hist, rain, fluxes, village_condition, start, req.as_of)
    forecast_rows = _forecast_weather(inputs.grid, req.as_of, req.forecast_days) if req.forecast_days else []
    last_seen = max((w.date for w in inputs.weather), default=req.as_of)
    risk_weather = list(inputs.weather) + [w for w in forecast_rows if w.date > last_seen]
    doc["risk"] = _risk_windows(risk_inputs, risk_weather, req.as_of, kb)
    if req.forecast_days:                    # keys only when asked, so plain runs keep their exact output
        for wins in doc["risk"]["by_field"].values():
            for w in wins:
                w["forecast"] = w["end"] > last_seen.isoformat()    # rests on forecast days
        doc["forecast"] = _forecast_summary(forecast_rows, last_seen) if forecast_rows else None
    if req.detail:
        for r in doc["records"]:
            r["looks"] = recs[str(r["field_id"])].get("stress_looks") or []
        doc["weather"] = _weather_detail(inputs.weather, bucket, fluxes if (req.soil_map or req.drought_panel) else None)
    if req.impute:
        for r in doc["records"]:
            r["gap_fills"] = recs[str(r["field_id"])].get("gap_fills") or []
    doc["knowledge"] = kb.provenance(r["crop"] for r in recs.values() if r["crop"] not in UNKNOWN_CROPS)
    doc["knowledge"]["onset_rule"] = {"source": onset_source, "anchors_sowing": onset_anchored,
                                      **{k: getattr(onset_rule, k) for k in onset_rule.__dataclass_fields__}}
    doc["knowledge"]["water_balance"] = wb          # what the bucket actually used (soil map or default)
    return doc


def _last_bare_look(obs_dates: list, ndvi: np.ndarray, weight: np.ndarray, before: date) -> Optional[date]:
    """The last clear look with bare soil (NDVI below BARE_NDVI) before ``before`` (the peak)."""
    bare = [d for d, v, w in zip(obs_dates, ndvi, weight)
            if w > 0 and np.isfinite(v) and v < ph.BARE_NDVI and d < before]
    return max(bare) if bare else None


def _adapt_timing(days: list, z: np.ndarray, sup: np.ndarray, curve: rf.CropCurve, declared: date,
                  as_of: date, bare_until: Optional[date] = None) -> dict:
    """Fit the reference curve's start and duration to the field's own NDVI around the declared date.

    Returns the model's establishment date (the curve's day 0 on this field) and season
    stretch, with the fit quality. ``used`` is False when the fit is poor or the rise of
    the canopy has not been seen, and then the declared timing stands.
    """
    lo = declared - timedelta(days=ADAPT_EARLY_DAYS)
    # The field was still bare on its last bare look: the crop cannot have been established
    # much before it (Ankireddypally 2026: bare on the declared date, NDVI 0.14; a fast,
    # irrigated canopy had pulled the fit 26 days earlier).
    if bare_until is not None and bare_until - timedelta(days=ADAPT_EMERGENCE_DAYS) > lo:
        lo = min(bare_until - timedelta(days=ADAPT_EMERGENCE_DAYS), declared)
    hi = min(declared + timedelta(days=ADAPT_LATE_DAYS), as_of)
    if hi <= lo:
        return {"used": False, "reason": "season too short to fit"}
    # Before senescence is seen, a later start and a longer season fit the green-up equally
    # well. Among fits about as good as the best, take the one closest to the reference
    # season length: the season is stretched only when the data demand it.
    fits = [f for f in (rf.fit_curve(days, z, sup, curve, lo, hi, stretches=(s,)) for s in ADAPT_STRETCHES)
            if f is not None]
    if not fits:
        return {"used": False, "reason": "too few clear looks or no canopy rise yet"}
    best = min(f.rmse for f in fits)
    fit = min((f for f in fits if f.rmse <= best * ADAPT_RMSE_TIE + ADAPT_RMSE_TIE_ABS),
              key=lambda f: (abs(np.log(f.stretch)), f.rmse))
    out = {"date": fit.sowing.isoformat(), "stretch": round(float(fit.stretch), 3), "rmse": round(float(fit.rmse), 4),
           "shift_days": (fit.sowing - declared).days, "rise_seen": round(float(fit.rise_support), 2),
           "season_days": int(round(curve.season_days * fit.stretch))}
    if fit.rmse > ADAPT_MAX_RMSE:
        return {**out, "used": False, "reason": f"poor fit (rmse {fit.rmse:.3f})"}
    if fit.rise_support < 0.3:
        return {**out, "used": False, "reason": "canopy rise not seen clearly (cloud gap)"}
    return {**out, "used": True,
            "note": ("Crop timing fitted to this field's own canopy: establishment "
                     f"{abs(out['shift_days'])} days {'after' if out['shift_days'] >= 0 else 'before'} the declared date, "
                     f"season {out['stretch']:.2f}x the reference length.")}


def _record_status(rec: dict) -> str:
    """Plan §7 agreement rule. With no field visits, `confirmed` needs all three:
    the classifier (status confirmed: calibrated p and margin passed, cycle
    complete), the phenology curve check (decisive and agreeing), and sowing
    evidence. Older classification results carry no status (their confidence
    was renormalised to 1.0), so they can never be confirmed here."""
    cls = (rec.get("classification") or {}).get("status")
    check = rec.get("phenology_check") or {}
    if "crop_unknown" in rec["qa_flags"]:
        return "crop_unknown"
    if "phenology_disagrees_with_class" in rec["qa_flags"]:
        return "phenology_disagrees"
    if rec["phenology_status"] == "no_data":
        return "insufficient_evidence"
    if cls == "intercrop":
        return "intercrop"
    agrees = (cls == "confirmed" and check.get("checked") and not check.get("disagrees")
              and rec["phenology_status"] == "ok"
              and rec["sowing"]["status"] in ("estimated", "provided"))
    return "confirmed" if agrees else "provisional"


def _impute(req, inputs, masks, ids, s2_idx, recs, curve_by_id, curves_lib, od, series, W, radar):
    """Per-field cloud gap filling (impute.py) on the season's Sentinel-2 dates."""
    from src.raster import impute as im

    ctxs = []
    for j, fid in enumerate(ids):
        rec, c = recs[fid], curve_by_id.get(fid)
        crop = rec.get("crop")
        h = rec.get("harvest") or {}
        end = date.fromisoformat(h["date"]) if h.get("observed") and h.get("date") else req.as_of
        # No crop cycle in the imagery: a curve-based fill would invent a canopy, so none.
        cycle = rec.get("phenology_status") == "ok"
        ctxs.append(im.FieldContext(field_id=fid, j=j, pixels=masks[fid].full,
                                    curve=curves_lib.get(crop) if crop and cycle else None,
                                    sowing=c.sowing if c is not None else None,
                                    stretch=float(c.stretch) if c is not None else 1.0, end=end))
    s1 = inputs.s1
    result = im.impute(inputs.s2.dates, s2_idx, inputs.s2.bands.get("cs_cdf"), ctxs, od,
                       {k: series[k] for k in ("ndvi", "ndre", "ndmi") if k in series}, W, radar, inputs.weather,
                       s1_vh=s1.bands.get("VH") if s1 is not None and s1.n else None,
                       s1_dates=list(s1.dates) if s1 is not None and s1.n else None)
    for fid in ids:
        recs[fid]["gap_fills"] = [f.to_dict() for f in result.fills.get(fid, [])]
    return result


def _write_products(req, inputs, masks, lab, ids, s2_idx, s2_share, recs, curve_by_id, bank, imputation=None):
    idx = pr.ProductIndex(req.out_dir)
    grid = inputs.grid
    in_fields = lab > 0
    if s2_idx:
        for t, d in enumerate(inputs.s2.dates):
            filled = imputation.images.get(t) if imputation is not None else None
            clear = float(np.isfinite(s2_idx["ndvi"][t][in_fields]).mean()) if in_fields.any() else 0.0
            if clear < PRODUCT_CLEAR_MIN and not filled:
                continue
            for name in ("ndvi", "ndre", "ndmi"):
                if filled and name in filled:
                    item = idx.add(name, filled[name], grid, when=d, sensor="Sentinel-2", clear_fraction=clear,
                                   note="Cloud gaps filled (field level + spatial pattern); see quality per farm")
                    item["imputed"] = True
                    item["quality"] = imputation.quality.get(t, {})
                else:
                    idx.add(name, s2_idx[name][t], grid, when=d, sensor="Sentinel-2", clear_fraction=clear)
            if clear < PRODUCT_CLEAR_MIN:
                continue                       # a filled-only date: no water, anomaly or class maps
            if req.detail and "B3" in inputs.s2.bands and "B8" in inputs.s2.bands:
                # Surface water (McFeeters NDWI, green vs NIR): flooding, waterlogging, irrigation.
                ndwi = ix._nd(inputs.s2.bands["B3"][t], inputs.s2.bands["B8"][t])
                ndwi = np.where(np.isfinite(s2_idx["ndvi"][t]), ndwi, np.nan).astype(np.float32)
                idx.add("ndwi", ndwi, grid, when=d, sensor="Sentinel-2", clear_fraction=clear)
            # Anomaly and stress class from the same pixels as the field records.
            z = np.full(grid.shape, np.nan, np.float32)
            cls = np.full(grid.shape, np.nan, np.float32)
            for j, fid in enumerate(ids):
                rec = recs[fid]
                look = next((lk for lk in rec.get("stress_looks", []) if lk["date"] == d.isoformat()), None)
                c = curve_by_id[fid]
                if look is None or c.sowing is None or look.get("das") is None:
                    continue
                ref = bank.get(c)
                das = look["das"]
                if not (0 <= das < st.MAX_DAS) or "ndvi" not in ref.median or not np.isfinite(ref.median["ndvi"][das]):
                    continue
                pix = masks[fid].stat_pixels()
                zz = (s2_idx["ndvi"][t] - ref.median["ndvi"][das]) / ref.effective_spread("ndvi", das, c.sowing_sigma)
                z[pix] = zz[pix]
                c_px = np.select([~np.isfinite(zz), zz >= st.Z_MILD, zz >= st.Z_MODERATE, zz >= st.Z_SEVERE],
                                 [np.nan, 1, 2, 3], 4).astype(np.float32)
                if look.get("class") == "establishing":
                    c_px = np.where(np.isfinite(zz), 5, np.nan).astype(np.float32)
                cls[pix] = c_px[pix]
                # The edge ring the score leaves out (mixed with the neighbours): marked, not scored,
                # so a map can draw it with the field's class and keep NaN for cloud only.
                edge = masks[fid].full & ~pix & np.isfinite(s2_idx["ndvi"][t]) & ~np.isfinite(cls)
                cls[edge] = pr.EDGE_NOT_SCORED
            if np.isfinite(z).any():
                idx.add("anomaly", z, grid, when=d, sensor="Sentinel-2", clear_fraction=clear,
                        note="NDVI z-score vs same-crop fields at the same days after sowing")
                idx.add("stress_class", cls, grid, when=d, sensor="Sentinel-2", clear_fraction=clear,
                        classes=pr.STRESS_CLASSES)
    if inputs.s1 is not None and inputs.s1.n:
        for t, d in enumerate(inputs.s1.dates):
            vh = inputs.s1.bands["VH"][t]
            from scipy.ndimage import uniform_filter
            # 3x3 boxcar in linear power for display; field statistics average more pixels.
            lin = np.where(np.isfinite(vh), vh, 0.0)
            cnt = uniform_filter(np.isfinite(vh).astype(float), 3)
            with np.errstate(invalid="ignore", divide="ignore"):
                db = 10 * np.log10(uniform_filter(lin, 3) / cnt)
            db[~np.isfinite(vh)] = np.nan
            meta = inputs.s1.meta[t] if inputs.s1.meta else {}
            idx.add("vh", db.astype(np.float32), grid, when=d,
                    sensor=f"Sentinel-1 {meta.get('pass', '')} orbit {meta.get('relative_orbit', '')}",
                    clear_fraction=float(np.isfinite(vh[in_fields]).mean()) if in_fields.any() else None)
            if req.detail and "VV" in inputs.s1.bands:
                vv = inputs.s1.bands["VV"][t]
                lin_v = np.where(np.isfinite(vv), vv, 0.0)
                cnt_v = uniform_filter(np.isfinite(vv).astype(float), 3)
                with np.errstate(invalid="ignore", divide="ignore"):
                    db_v = 10 * np.log10(uniform_filter(lin_v, 3) / cnt_v)
                db_v[~np.isfinite(vv)] = np.nan
                idx.add("vv", db_v.astype(np.float32), grid, when=d,
                        sensor=f"Sentinel-1 {meta.get('pass', '')} orbit {meta.get('relative_orbit', '')}",
                        clear_fraction=float(np.isfinite(vv[in_fields]).mean()) if in_fields.any() else None)
    sow = np.full(grid.shape, np.nan, np.float32)
    stage = np.full(grid.shape, np.nan, np.float32)
    stage_codes = {"pre-sowing": 1, "emergence": 2, "establishment": 2, "vegetative": 3, "tillering": 3,
                   "grand growth": 3, "flowering": 4, "boll": 4, "reproductive": 4, "pod fill": 4,
                   "heading": 4, "grain fill": 4, "fill": 4, "bulking": 4, "maturity": 5,
                   "ripening": 5, "harvested": 6, "squaring": 3, "boll_development": 4,
                   "boll_opening": 5, "picking": 5}
    for fid in ids:
        r = recs[fid]
        pix = masks[fid].full
        if r["sowing"].get("date"):
            sow[pix] = date.fromisoformat(r["sowing"]["date"]).timetuple().tm_yday
        code = stage_codes.get(r.get("stage"))
        if code:
            stage[pix] = code
    idx.add("sowing_doy", sow, grid, scale="sowing_doy", note="Field sowing estimate, painted per field")
    idx.add("stage", stage, grid, when=req.as_of, classes=pr.STAGE_CLASSES, note="Stage as of the run date")
    idx.save()
    return idx.items


def _iso(d):
    return d.isoformat() if isinstance(d, date) else d


def _forecast_weather(grid: Grid, as_of: date, days: int) -> list:
    """Open-Meteo forecast for the village centre as WeatherDay rows (empty when unavailable)."""
    from src.raster.weather import WeatherDay, finalize_day

    try:
        from data_acquisition import open_meteo
    except ImportError:
        return []
    lon0, lat0, lon1, lat1 = grid.lonlat_bounds()
    lat, lon = (lat0 + lat1) / 2, (lon0 + lon1) / 2
    try:
        rows = open_meteo.daily_weather(lat, lon, as_of + timedelta(days=1), as_of + timedelta(days=int(days)))
    except Exception as exc:  # noqa: BLE001
        logger.warning("forecast skipped: %s", exc)
        return []
    out = []
    for day, r in sorted(rows.items()):
        if r.get("tmax") is None:
            continue
        rain = float(r.get("rain") or 0.0)
        w = WeatherDay(date=day, rain_p10=rain, rain_p50=rain, rain_p90=rain,
                       tmean=float(r.get("tmean") or (r["tmax"] + (r.get("tmin") or r["tmax"])) / 2),
                       tmax=float(r["tmax"]), tmin=float(r.get("tmin") if r.get("tmin") is not None else r["tmax"]))
        if r.get("vpd") is not None:
            w.vpd = float(r["vpd"])
        if r.get("et0") is not None:
            w.et0 = float(r["et0"])
        if r.get("sw_rad") is not None:
            w.par = 0.48 * float(r["sw_rad"])
        if r.get("soil_moisture") is not None:
            w.soil_moisture = float(r["soil_moisture"])
        out.append(finalize_day(w, lat))
    return out


def _weather_detail(weather: list, bucket: dict, fluxes: Optional[dict] = None) -> dict:
    """The village weather the run used, one row per day (observed; never forecast)."""
    def num(v, nd=1):
        return round(float(v), nd) if v is not None and np.isfinite(float(v)) else None

    days = [{"date": w.date.isoformat(), "rain_mm": num(w.rain_p50), "tmax": num(w.tmax), "tmin": num(w.tmin),
             "et0": num(w.et0, 2), "vpd": num(w.vpd, 2),
             "soil_water": num(bucket.get(w.date), 3) if bucket.get(w.date) is not None else None}
            for w in sorted(weather, key=lambda w: w.date)]
    if fluxes:                                       # S14: daily actual ET and crop water demand (mm)
        for row in days:
            f = fluxes.get(date.fromisoformat(row["date"]))
            row["aet"] = num(f["aet"], 2) if f else None
            row["demand"] = num(f["demand"], 2) if f else None
    return {"source": "CHIRPS rain (5 km), ERA5-Land temperature (9 km); village level", "days": days,
            "soil_water_note": "Root-zone water as a share of capacity from a village water balance."}


def _forecast_summary(rows: list, after: date) -> dict:
    days = [w for w in rows if w.date > after]
    return {"source": "open_meteo_forecast", "days": [
        {"date": w.date.isoformat(), "rain_mm": round(w.rain_p50, 1), "tmax": round(w.tmax, 1),
         "tmin": round(w.tmin, 1), "vpd": round(w.vpd, 2)} for w in days],
        "note": "Forecast weather; used only for risk windows ahead."}


def _risk_windows(risk_inputs: dict, weather, as_of: date, kb: kn.EngineKnowledge) -> dict:
    """Pest / disease risk windows per field: the crop's stage on each day x
    the village weather, against the crop's rules (generic rules where it has
    none). Risk windows, never detections."""
    from fi_core import risk

    by_field: dict[str, list] = {}
    rules_of: dict[str, list] = {}
    memo: dict[tuple, list] = {}       # village weather is shared: same crop + timing = same windows
    tmean_days = _tmean_by_day(weather)
    for fid, (crop, sow, stretch, curve, harvest_day) in risk_inputs.items():
        key = (crop, sow, round(float(stretch), 3), harvest_day)
        if key not in memo:
            if crop not in rules_of:
                rules_of[crop] = kb.risk_rules(crop)

            def stage_at(d, sow=sow, stretch=stretch, curve=curve, harvest_day=harvest_day, crop=crop):
                done = harvest_day is not None and d >= harvest_day
                return _crop_stage(kb, crop, sow, d, stretch, curve, done, tmean_days), (d - sow).days

            memo[key] = risk.evaluate(rules_of[crop], weather, stage_at, as_of)
        wins = [dict(w) for w in memo[key]]
        if wins:
            by_field[fid] = wins
    active = [w for ws in by_field.values() for w in ws if w["active"]]
    return {
        "note": risk.NOTE,
        "fields_with_active": sum(1 for ws in by_field.values() if any(w["active"] for w in ws)),
        "active_by_agent": dict(sorted(Counter(w["agent"] for w in active).items())),
        "by_field": by_field,
    }


def _document(req: VillageRequest, recs: dict, masks: dict, onset: sw.Onset, cal: dict,
              products: Optional[list], inputs: Inputs, curves_lib: dict,
              kb: Optional[kn.EngineKnowledge] = None) -> dict:
    """Records in the §7 contract, plus the farms / zones / fields shapes the
    existing monitoring page already draws."""
    by_id = {str(f["field_id"]): f for f in req.fields}
    farms, zones, features = [], [], []
    stress_counts: dict[str, int] = {}
    for fid, r in recs.items():
        f = by_id[fid]
        s = r.get("stress") or {}
        latest = s.get("latest_type") or (s.get("latest_class") if s.get("latest_class") == "healthy" else None)
        label = (latest or "Unspecified").replace("healthy", "Healthy")
        stress_counts[label] = stress_counts.get(label, 0) + 1
        y = r.get("yield") or {}
        sow = r["sowing"]
        farms.append({
            "field_id": fid, "crop": r["crop"], "area_ha": f.get("area_ha") or r["area_ha"],
            "confidence": r.get("confidence"),
            "confidence_basis": r.get("confidence_basis"),
            "status": r["status"], "sowing_date": sow.get("date"), "sowing_p10": sow.get("p10"),
            "sowing_p90": sow.get("p90"), "harvest_date": r["harvest"].get("date"),
            "stage": r["stage"], "yield_t_ha": y.get("yield_t_ha"), "yield_index": y.get("yield_index"),
            "stress": label if latest else None, "qa_flags": r["qa_flags"],
            "crop_group": (r.get("crop_group") or {}).get("group"),
        })
        zones.append({
            "zone_id": f"{fid}-z1", "kind": "crop", "crop": r["crop"], "source_field_id": fid,
            "pixel_count": r["n_interior_pixels"], "split_reason": "boundary",
            "sowing": {"known": sow["status"] in ("estimated", "provided"), "date": sow.get("date"),
                       "early": sow.get("p10"), "late": sow.get("p90"),
                       "sources": sow.get("sources"), "note": sow.get("note"), "status": sow["status"]},
            "harvest": {"observed": r["harvest"]["observed"], "date": r["harvest"].get("date"),
                        "early": (r["harvest"].get("window") or {}).get("start"),
                        "late": (r["harvest"].get("window") or {}).get("end"),
                        "note": _multi_pick_note(kb, r["crop"])},
            "progress": {"stage": r["stage"], "peak": r.get("peak"),
                         "harvest_window": [(r["harvest"].get("window") or {}).get("start"),
                                            (r["harvest"].get("window") or {}).get("end")]},
            "yield": ({"t_ha": y.get("yield_t_ha"), "low": y.get("yield_p10"), "high": y.get("yield_p90"),
                       "reference_pool": y.get("basis"), "note": y.get("label") or y.get("note")}
                      if y.get("yield_index") is not None else None),
            "intervals": [{"date": lk["date"], "kind": "optical",
                           "stress": {"type": lk.get("type") or ("Healthy" if lk.get("class") == "healthy" else None),
                                      "stressed_fraction": lk.get("stressed_fraction"),
                                      "class": lk.get("class"), "confirmed": lk.get("confirmed")}}
                          for lk in r.get("stress_looks", [])],
        })
        props = {
            "field_id": fid, "zone_id": f"{fid}-z1", "crop": r["crop"], "crop_name": r["crop"],
            "confidence": r.get("confidence"), "confidence_basis": r.get("confidence_basis"),
            "status": r["status"], "stress": label, "stage": r["stage"],
            "sowing_date": sow.get("date"), "sowing_p10": sow.get("p10"), "sowing_p90": sow.get("p90"),
            "harvest_date": r["harvest"].get("date"), "yield_t_ha": y.get("yield_t_ha"),
            "yield_low": y.get("yield_p10"), "yield_high": y.get("yield_p90"),
            "yield_index": y.get("yield_index"), "area_ha": f.get("area_ha") or r["area_ha"],
            "pixel_basis": r["pixel_basis"], "qa_flags": ",".join(r["qa_flags"]),
            "crop_group": (r.get("crop_group") or {}).get("group"),
            "color": _STRESS_COLORS.get(label, _STRESS_COLORS["Unspecified"]),
        }
        features.append({"type": "Feature", "geometry": f["geometry"], "properties": props})

    sowings = sorted(fm["sowing_date"] for fm in farms if fm.get("sowing_date"))
    yields = [fm["yield_t_ha"] for fm in farms if isinstance(fm.get("yield_t_ha"), (int, float))]
    confs = [fm["confidence"] for fm in farms if isinstance(fm.get("confidence"), (int, float))]
    return {
        "engine": ENGINE_VERSION,
        "name": req.name, "season": req.season, "as_of": req.as_of.isoformat(),
        "crop": sorted({r["crop"] for r in recs.values()})[0] if len({r["crop"] for r in recs.values()}) == 1 else "multiple",
        "crops": sorted({r["crop"] for r in recs.values()}),
        "farm_count": len(farms), "zone_count": len(zones),
        "confidence": round(float(np.mean(confs)), 4) if confs else None,
        "farms": farms, "zones": zones,
        "fields": {"type": "FeatureCollection", "features": features},
        "records": [{k: v for k, v in r.items() if k != "stress_looks"} for r in recs.values()],
        "cluster_summary": {
            "cluster_id": req.lineage.get("cluster_id"), "village": req.lineage.get("village"),
            "farm_count": len(farms), "excluded_count": 0,
            "mean_yield_t_ha": round(float(np.mean(yields)), 3) if yields else None,
            "sowing_earliest": sowings[0] if sowings else None,
            "sowing_latest": sowings[-1] if sowings else None,
            "stress_counts": stress_counts,
            "status_counts": _count(fm["status"] for fm in farms),
            "crop_group_counts": _count(((r.get("crop_group") or {}).get("group") or
                                         f"undecided:{(r.get('crop_group') or {}).get('status', 'no_fit')}")
                                        for r in recs.values()),
            "crop_group_area_ha": _area_by_group(recs),
        },
        "skipped": [],
        "onset": {"date": _iso(onset.date), "cumulative_mm": round(onset.cumulative_mm, 1),
                  "false_starts": [_iso(d) for d in onset.false_starts], "note": onset.note},
        "calibration": cal,
        "grid": {"epsg": inputs.grid.epsg, "width": inputs.grid.width, "height": inputs.grid.height,
                 "res_m": inputs.grid.res, "bounds_lonlat": inputs.grid.lonlat_bounds()},
        "observations": {
            "s2_dates": [d.isoformat() for d in (inputs.s2.dates if inputs.s2 else [])],
            "landsat_dates": [d.isoformat() for d in (inputs.landsat.dates if inputs.landsat else [])],
            "s1_dates": [d.isoformat() for d in (inputs.s1.dates if inputs.s1 else [])],
        },
        "rasters": {"products": products} if products is not None else None,
        "lineage": req.lineage,
        "models": {"engine": ENGINE_VERSION, "reference_curves": {
            k: {"source": c.source, "n_fields": c.n_fields} for k, c in sorted(curves_lib.items())}},
        "limits": [
            "Field numbers come from the same 10 m pixels as the maps. Fields under 8 interior "
            "pixels are flagged low_resolution and carry no within-field map.",
            "Weather (rain, temperature, soil water) is village-level: CHIRPS 5 km, ERA5-Land 9 km.",
            "Stress compares each field with same-crop fields at the same days after sowing. "
            "Pests and diseases are not identified.",
            "Yield is a relative index; tonnes per hectare appear only when an official district "
            "average is supplied, and are not field-calibrated.",
            "Reference crop curves: " + ", ".join(
                f"{k} ({c.source})" for k, c in sorted(curves_lib.items())) + ".",
        ],
    }


def _area_by_group(recs: dict) -> dict:
    out: dict = {}
    for r in recs.values():
        g = (r.get("crop_group") or {}).get("group") or "undecided"
        out[g] = round(out.get(g, 0.0) + float(r.get("area_ha") or 0.0), 2)
    return out


def _count(items) -> dict:
    out: dict = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return out


_STRESS_COLORS = {
    "Healthy": "#009E73", "Water stress": "#0072B2", "Nutrient deficiency": "#E69F00",
    "Waterlogging": "#56B4E9", "Canopy damage (cause unconfirmed)": "#CC79A7",
    "Sub-optimal growth": "#F0E442", "Unspecified": "#8F8779",
}
