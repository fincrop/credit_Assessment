"""Village drought panel (S3 + S13, docs/deep-research-report-reviewed.md section 10.3).

Separate indicators, each with its own status (thresholds in fi_knowledge drought/indicators.yaml);
never one merged drought score. Rainfall first (exposure), then impact signals:

    rain_deviation_pct   season-to-date rain vs the 1991-2020 mean for the same dates
    spi_1, spi_3         Standardized Precipitation Index, last 30 / 90 days (gamma fit, McKee 1993)
    dry_spell_days       longest run of days under 2.5 mm since season start (village weather)
    vci_pct              Vegetation Condition Index from the village normal (latest observed bin)
    soil_water_pct       village root-zone water, share of capacity (water balance, latest day)
    mai_pct              moisture adequacy, last 28 days: actual ET / crop water demand

Rain totals for the current year and every base year come from one CHIRPS v2 pull over the
same area (village box + 10 km, mean), so the current value and its climatology share a
dataset. CHIRPS v3 was checked and not adopted (scripts/chirps_v3_parity_2026-12.json).
Cached per village and as-of date. Village-level only: never a parcel claim.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

CHIRPS = "UCSB-CHG/CHIRPS/DAILY"
BASE_YEARS = range(1991, 2021)
DRY_DAY_MM = 2.5
MAI_DAYS = 28
RECIPE = "chirps-v2-box10km-mean-v1"
NOTE = ("Village-level drought indicators, each with its own status; no combined score. "
        "Rainfall and SPI describe exposure; VCI, soil water and moisture adequacy describe impact.")


def _same_day(y: int, d: date) -> date:
    """``d``'s month and day in year ``y`` (29 Feb -> 28 Feb)."""
    try:
        return date(y, d.month, d.day)
    except ValueError:
        return date(y, d.month, 28)


def windows_for(season_start: date, as_of: date) -> dict[str, tuple[date, date]]:
    """The three windows for the current season: season-to-date, last 30 and last 90 days."""
    return {"season": (season_start, as_of), "d30": (as_of - timedelta(days=29), as_of),
            "d90": (as_of - timedelta(days=89), as_of)}


def shifted(windows: dict[str, tuple[date, date]], as_of: date, year: int) -> dict[str, tuple[date, date]]:
    """The same windows moved to the season that ends in ``year`` (same calendar days)."""
    dy = year - as_of.year
    return {k: (_same_day(a.year + dy, a), _same_day(b.year + dy, b)) for k, (a, b) in windows.items()}


def rain_history(grid, season_start: date, as_of: date, cache: Optional[Path] = None) -> Optional[dict]:
    """{"current": {window: mm}, "base": {window: [mm per base year]}} or None when unavailable."""
    path = cache / f"rain_history_{season_start.isoformat()}_{as_of.isoformat()}.json" if cache else None
    if path is not None and path.is_file():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if doc.get("recipe") == RECIPE:
                return doc
        except (OSError, json.JSONDecodeError):
            pass
    wins = windows_for(season_start, as_of)
    years = list(BASE_YEARS) + [as_of.year]
    try:
        from src.raster.fetch import _ee

        ee = _ee()
        lon0, lat0, lon1, lat1 = grid.lonlat_bounds()
        region = ee.Geometry.Rectangle([lon0, lat0, lon1, lat1]).buffer(10_000)
        col = ee.ImageCollection(CHIRPS).select("precipitation")
        feats = []
        for y in years:
            for key, (a, b) in shifted(wins, as_of, y).items():
                total = col.filterDate(a.isoformat(), (b + timedelta(days=1)).isoformat()).sum()
                feats.append(ee.Feature(None, {"y": y, "k": key, "mm": total.reduceRegion(
                    ee.Reducer.mean(), region, 5000, maxPixels=1e8, bestEffort=True).get("precipitation")}))
        info = ee.FeatureCollection(feats).getInfo()
    except Exception as exc:  # noqa: BLE001 - the panel degrades, the run continues
        logger.warning("rain history skipped: %s", str(exc)[:200])
        return None
    current: dict = {}
    base: dict = {k: [] for k in wins}
    for f in info.get("features", []):
        p = f.get("properties") or {}
        if p.get("mm") is None:
            continue
        if int(p["y"]) == as_of.year:
            current[p["k"]] = float(p["mm"])
        else:
            base[p["k"]].append(float(p["mm"]))
    doc = {"recipe": RECIPE, "current": current, "base": base, "base_years": f"{BASE_YEARS[0]}-{BASE_YEARS[-1]}",
           "windows": {k: [a.isoformat(), b.isoformat()] for k, (a, b) in wins.items()}}
    if path is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(doc), encoding="utf-8")
        except OSError:
            pass
    return doc


def spi(history: list[float], value: Optional[float]) -> Optional[float]:
    """SPI of ``value`` against ``history`` (gamma fit on the wet years plus a zero-rain probability)."""
    if value is None or len(history) < 20:
        return None
    from scipy import stats

    wet = [h for h in history if h > 0]
    q = 1.0 - len(wet) / len(history)
    if len(wet) < 10 or len(set(round(w, 3) for w in wet)) < 3:
        return None
    a, loc, scale = stats.gamma.fit(wet, floc=0)
    h = q + (1.0 - q) * (stats.gamma.cdf(value, a, loc=loc, scale=scale) if value > 0 else 0.0)
    h = min(max(h, 0.001), 0.999)
    return round(float(stats.norm.ppf(h)), 2)


def longest_dry_spell(rain_by_day: dict[date, float], start: date, end: date) -> Optional[int]:
    days = [d for d in rain_by_day if start <= d <= end]
    if not days:
        return None
    run = best = 0
    d = start
    while d <= end:
        r = rain_by_day.get(d)
        run = run + 1 if (r is not None and r < DRY_DAY_MM) else 0
        best = max(best, run)
        d += timedelta(days=1)
    return best


def vci(village_condition: Optional[dict]) -> Optional[float]:
    """VCI (%) at the latest bin with a current value: (cur - min) / (max - min) over the normal years."""
    vc = village_condition or {}
    cur, lo, hi = vc.get("current") or [], vc.get("normal_min") or [], vc.get("normal_max") or []
    for i in range(min(len(cur), len(lo), len(hi)) - 1, -1, -1):
        c, a, b = cur[i], lo[i], hi[i]
        if c is not None and a is not None and b is not None and b - a > 0.02:
            return round(max(0.0, min(100.0, (c - a) / (b - a) * 100.0)), 1)
    return None


def mai(fluxes: dict, as_of: date, days: int = MAI_DAYS) -> Optional[float]:
    """Moisture adequacy (%) over the last ``days``: sum of actual ET / sum of crop water demand."""
    aet = dem = 0.0
    for d, f in fluxes.items():
        if as_of - timedelta(days=days - 1) <= d <= as_of:
            aet += f["aet"]
            dem += f["demand"]
    return round(100.0 * aet / dem, 1) if dem > 0 else None


def panel(history: Optional[dict], rain_by_day: dict[date, float], fluxes: dict,
          village_condition: Optional[dict], season_start: date, as_of: date) -> dict:
    """The indicator panel: {indicators: {key: {value, status, ...}}, ...}."""
    from fi_core.knowledge import classify_drought, drought_indicators

    values: dict[str, Optional[float]] = {k: None for k in drought_indicators()}
    if history:
        base, cur = history.get("base") or {}, history.get("current") or {}
        season_base = base.get("season") or []
        if cur.get("season") is not None and len(season_base) >= 20:
            mean = sum(season_base) / len(season_base)
            if mean >= 5.0:                                # a dry-season window says nothing
                values["rain_deviation_pct"] = round(100.0 * (cur["season"] - mean) / mean, 1)
        values["spi_1"] = spi(base.get("d30") or [], cur.get("d30"))
        values["spi_3"] = spi(base.get("d90") or [], cur.get("d90"))
    values["dry_spell_days"] = longest_dry_spell(rain_by_day, season_start, as_of)
    values["vci_pct"] = vci(village_condition)
    last = max((d for d in fluxes if d <= as_of), default=None)
    values["soil_water_pct"] = round(100.0 * fluxes[last]["frac"], 1) if last else None
    values["mai_pct"] = mai(fluxes, as_of)
    out = {}
    for key, ind in drought_indicators().items():
        v = values.get(key)
        out[key] = {"value": None if v is None or (isinstance(v, float) and math.isnan(v)) else v,
                    "status": classify_drought(key, v), "label": ind.label, "unit": ind.unit,
                    "watch": ind.watch, "alert": ind.alert, "direction": ind.direction,
                    "source": ind.source, "knowledge_status": ind.status, "note": ind.note}
    return {"indicators": out, "as_of": as_of.isoformat(), "season_start": season_start.isoformat(),
            "base_years": (history or {}).get("base_years"), "rain_source": "CHIRPS v2 (village box + 10 km)",
            "note": NOTE}
