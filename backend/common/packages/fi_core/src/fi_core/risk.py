"""Pest and disease risk windows: crop stage x daily weather (WP1 rule data, WP8 input).

A window says the weather and the crop stage *favour* a pest or disease. It is
never a detection; the satellite does not see pests. Rules are data:

  * crop rules sit in the crop's packs (``risk_rules``), merged by id across
    scopes, so a local pack can retune one rule;
  * generic rules (``fi_knowledge/data/risk/generic.yaml``) cover any crop that
    has no rule of the same kind. They are what makes a crop or a place with no
    pack still get sensible, conservative windows.

Daily relative humidity is not in the weather feed; it is derived from mean
temperature and ERA5 vapour-pressure deficit (Tetens saturation pressure).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from typing import Callable, Iterable, Optional

import yaml

from fi_core.knowledge.schema import RiskRule

NOTE = "Weather and crop stage favour this; a risk window, not a detection."


def saturation_vp_kpa(t_c: float) -> float:
    return 0.6108 * math.exp(17.27 * t_c / (t_c + 237.3))


def rh_from_vpd(tmean_c: float, vpd_kpa: float) -> Optional[float]:
    """Daily mean RH (%) from mean temperature and VPD; None when unusable."""
    if tmean_c is None or vpd_kpa is None or not math.isfinite(tmean_c) or not math.isfinite(vpd_kpa):
        return None
    es = saturation_vp_kpa(tmean_c)
    return max(0.0, min(100.0, 100.0 * (1.0 - vpd_kpa / es)))


@dataclass(frozen=True)
class Day:
    date: date
    tmax: Optional[float]
    tmin: Optional[float]
    tmean: Optional[float]
    rh: Optional[float]
    rain: Optional[float]

    @classmethod
    def from_weather(cls, w) -> "Day":
        """From a WeatherDay-like object or dict (date, tmax, tmin, tmean, vpd, rain_p50)."""
        g = (lambda k: w.get(k)) if isinstance(w, dict) else (lambda k: getattr(w, k, None))
        tmean = g("tmean")
        rh = g("rh")
        if rh is None:
            rh = rh_from_vpd(tmean, g("vpd")) if tmean is not None else None
        rain = g("rain_p50") if g("rain_p50") is not None else g("rain")
        d = g("date")
        return cls(date.fromisoformat(d) if isinstance(d, str) else d,
                   g("tmax"), g("tmin"), tmean, rh, rain)


_BOUNDS = (("tmax", "tmax"), ("tmin", "tmin"), ("tmean", "tmean"), ("rh", "rh"), ("rain_mm", "rain"))


def day_matches(cond: dict, day: Day) -> bool:
    for key, attr in _BOUNDS:
        v = getattr(day, attr)
        lo, hi = cond.get(f"{key}_min"), cond.get(f"{key}_max")
        if lo is None and hi is None:
            continue
        if v is None or not math.isfinite(v):
            return False          # a missing value never confirms a risk
        if lo is not None and v < lo:
            return False
        if hi is not None and v > hi:
            return False
    return True


@lru_cache(maxsize=1)
def generic_rules() -> tuple[dict, ...]:
    from fi_knowledge import DATA_DIR

    raw = yaml.safe_load((DATA_DIR / "risk" / "generic.yaml").read_text(encoding="utf-8")) or {}
    out = []
    for r in raw.get("rules", []):
        d = RiskRule.model_validate(r).model_dump(mode="json", exclude_none=True)
        d["scope"] = "generic"
        out.append(d)
    return tuple(out)


def rules_for(crop_rules: Iterable[dict]) -> list[dict]:
    """Crop rules, plus generic rules of any kind the crop has no rule for."""
    crop_rules = list(crop_rules)
    kinds = {r["kind"] for r in crop_rules}
    return crop_rules + [r for r in generic_rules() if r["kind"] not in kinds]


def _in_scope(rule: dict, stage: Optional[str], das: Optional[int]) -> bool:
    if das is None or das < 0:
        return False
    if rule.get("das"):
        lo, hi = rule["das"]
        if lo <= das <= hi:
            return True
    stages = rule.get("stages") or ()
    return bool(stage) and stage in stages


def evaluate(rules: Iterable[dict], weather: Iterable, stage_at: Callable[[date], tuple[Optional[str], Optional[int]]],
             as_of: date) -> list[dict]:
    """Risk windows over the observed weather.

    `stage_at(day)` gives (stage name, DAS) for that day. A window is a run
    of at least `min_run_days` consecutive qualifying days; it stays `active`
    for `expires_days` after its last qualifying day.
    """
    days = sorted((Day.from_weather(w) for w in weather), key=lambda d: d.date)
    days = [d for d in days if d.date <= as_of]
    out: list[dict] = []
    for rule in rules:
        cond = rule.get("day") or {}
        run: list[Day] = []

        def close(run=run):
            if len(run) < rule.get("min_run_days", 3):
                return
            n = len(run)
            high = rule.get("high_run_days")
            last = run[-1].date
            expires = last + timedelta(days=int(rule.get("expires_days", 5)))
            rh = [d.rh for d in run if d.rh is not None]
            tx = [d.tmax for d in run if d.tmax is not None]
            out.append({
                "rule_id": rule["id"], "kind": rule["kind"], "agent": rule["agent"],
                "start": run[0].date.isoformat(), "end": last.isoformat(), "days": n,
                "severity": "high" if high and n >= high else "moderate",
                "active": expires >= as_of, "expires": expires.isoformat(),
                "stage": stage_at(run[0].date)[0],
                "evidence": {
                    "mean_rh_pct": round(sum(rh) / len(rh), 1) if rh else None,
                    "mean_tmax_c": round(sum(tx) / len(tx), 1) if tx else None,
                    "rain_mm": round(sum(d.rain or 0.0 for d in run), 1),
                },
                "rule_scope": rule.get("scope"), "source": rule.get("source"),
                "status": rule.get("status"), "note": NOTE,
            })

        prev: Optional[date] = None
        for d in days:
            stage, das = stage_at(d.date)
            ok = _in_scope(rule, stage, das) and day_matches(cond, d)
            contiguous = prev is not None and (d.date - prev).days == 1
            if ok and (not run or contiguous):
                run.append(d)
            elif ok:
                close()
                run.clear()
                run.append(d)
            else:
                close()
                run.clear()
            prev = d.date
        close()
    out.sort(key=lambda w: (w["start"], w["rule_id"]))
    return out
