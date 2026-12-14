"""The signal envelope (S8 + S15, docs/deep-research-report-reviewed.md section 10.3).

Every number the API publishes for a parcel as one uniform record:

    indicator       machine name, e.g. crop_stage, sowing_date, spi_3, heat_stress_window
    value, unit     the value (null when withheld) and its unit
    period          {start, end} the value refers to
    support         parcel | village   (what area the value describes)
    category        condition | exposure | impact | risk_window
    status          normal / watch / alert / withheld / ... where the indicator has one
    confidence      high | medium | low, where the method gives one
    evidence        satellite | weather | satellite+weather | soil map | declared
    source          method or data source
    knowledge_level L0-L4 readiness of the crop knowledge used (crop-dependent values)
    method_version  engine / method version
    note            what it is not (e.g. "risk window, not a detection")

Built from stored records (parcel state, alerts, village baseline); nothing is recomputed.
"""
from __future__ import annotations

from typing import Any, Optional

from farm_monitoring.impact import EXPOSURE_TYPES, RISK_TYPES

ENVELOPE_VERSION = "signals_v1"


def _sig(indicator: str, value: Any, *, unit: Optional[str] = None, start: Optional[str] = None,
         end: Optional[str] = None, support: str = "parcel", category: str = "condition",
         status: Optional[str] = None, confidence: Optional[str] = None, evidence: Optional[str] = None,
         source: Optional[str] = None, knowledge_level: Optional[str] = None, method_version: Optional[str] = None,
         note: Optional[str] = None, **extra: Any) -> dict:
    out = {"indicator": indicator, "value": value, "unit": unit, "period": {"start": start, "end": end or start},
           "support": support, "category": category, "status": status, "confidence": confidence,
           "evidence": evidence, "source": source, "knowledge_level": knowledge_level,
           "method_version": method_version, "note": note}
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def _sowing_cues(ev: Optional[dict]) -> Optional[list]:
    """S9: which sowing cues the satellite gave (family, implied date, spread, used) and the radar
    looks per orbit track, for the sowing record. None when the run kept no evidence."""
    if not ev:
        return None
    out = [{"family": c.get("family"), "sowing": c.get("sowing"), "sigma_days": c.get("sigma_days"),
            "used": c.get("used")} for c in ev.get("cues") or []]
    radar = ev.get("radar") or {}
    if radar:
        out.append({"family": "radar_looks", "looks": radar.get("looks"),
                    "median_revisit_days": radar.get("median_revisit_days"),
                    "tracks": [{"track": t.get("track"), "looks": t.get("looks")} for t in radar.get("tracks") or []]})
    return out


def _iso(v) -> Optional[str]:
    return v.isoformat() if hasattr(v, "isoformat") else (str(v)[:10] if v else None)


def signals_for(parcel, state, alerts: list, baseline=None) -> list[dict]:
    """The parcel's signals, as the API publishes them."""
    out: list[dict] = []
    if state is None:
        return out
    as_of = _iso(state.as_of)
    engine = (state.versions or {}).get("engine") or "raster_v1"
    crop = state.crop_declared or (parcel.declared_crop if parcel else None)
    kcrop = ((state.knowledge or {}).get("crops") or {}).get(crop or "") or {}
    level = kcrop.get("readiness")
    sm = state.sowing_model or {}
    from_canopy = bool(sm.get("used"))
    small = (state.pixel_class or (parcel.pixel_class if parcel else None)) == "village_context"

    # Sowing
    width = None
    if state.sowing_p10 and state.sowing_p90:
        width = (state.sowing_p90 - state.sowing_p10).days
    check = sm.get("declared_check") or {}
    out.append(_sig("sowing_date", _iso(state.sowing_p50), unit="date", start=_iso(state.sowing_p10),
                    end=_iso(state.sowing_p90), evidence="satellite" if from_canopy else "declared",
                    confidence=None if width is None else "high" if width <= 10 else "medium" if width <= 25 else "low",
                    source="canopy curve fit + sowing posterior" if from_canopy else "farmer-declared date",
                    knowledge_level=level, method_version=engine,
                    declared_check=check.get("status"), note=check.get("note"),
                    cues=_sowing_cues(sm.get("evidence"))))
    # Stage and thermal time
    out.append(_sig("crop_stage", state.stage, start=as_of, evidence="satellite" if from_canopy else "declared",
                    source="pack stage bands at the field's fitted timing", knowledge_level=level,
                    method_version=engine, days_after_sowing=state.das))
    clock = state.phenology_clock or {}
    if clock.get("gdd_since_sowing") is not None:
        out.append(_sig("gdd_since_sowing", clock["gdd_since_sowing"], unit="degC_days", start=clock.get("sowing"),
                        end=as_of, support="village", evidence="weather", source="ERA5-Land village Tmax / Tmin",
                        knowledge_level=level, method_version=engine, base_temp_c=clock.get("base_temp_c"),
                        stage_clock=clock.get("clock")))
    # Health vs similar fields
    scored = [lk for lk in (state.looks or []) if lk.get("class") in ("healthy", "mild", "moderate", "severe")]
    last = scored[-1] if scored else None
    out.append(_sig("crop_health_vs_cohort", None if small or last is None else last.get("class"),
                    start=(last or {}).get("date"), category="condition", evidence="satellite",
                    status="withheld" if small else ("unavailable" if last is None else None),
                    confidence=None if small or last is None else ("high" if last.get("confirmed") else "medium"),
                    source="Sentinel-2 / Landsat looks vs same-crop fields (cohort z-scores)",
                    method_version=engine, stress_type=(last or {}).get("type"),
                    note="Plot too small for its own health score" if small else "Cause of any decline is not confirmed"))
    # Harvest and yield
    if state.harvest_start:
        out.append(_sig("harvest_window", None, start=_iso(state.harvest_start), end=_iso(state.harvest_end),
                        evidence="satellite" if from_canopy else "declared", source="pack harvest rule at fitted timing",
                        knowledge_level=level, method_version=engine))
    y = state.yield_estimate or {}
    if y:
        out.append(_sig("yield_index", y.get("yield_index"), unit="ratio", start=as_of, evidence="satellite",
                        status="withheld" if y.get("yield_index") is None else None,
                        source=y.get("basis"), knowledge_level=level, method_version=engine,
                        yield_t_ha=y.get("yield_t_ha"), note=y.get("label") or y.get("note")))
        ru = y.get("radiation_use") or {}
        if ru.get("basis") == "radiation_use":
            out.append(_sig("yield_attainable_radiation_use", ru.get("yield_t_ha"), unit="t/ha", start=_iso(state.sowing_p50),
                            end=as_of, evidence="satellite+weather", category="potential",
                            status="forecast" if (ru.get("observed_season_share") or 0) < 1 else None,
                            source="fAPAR x PAR x RUE x harvest index, CASA water scalar",
                            knowledge_level=level, method_version=engine, product=ru.get("product"),
                            low=ru.get("yield_p10"), high=ru.get("yield_p90"),
                            observed_season_share=ru.get("observed_season_share"), note=ru.get("label")))
    # Water (village bucket at this parcel's timing)
    w = state.water or {}
    if w:
        soil_ev = "soil map" if w.get("awc_scope") == "soil_map" else "default"
        out.append(_sig("water_adequacy_wrsi", w.get("wrsi_pct"), unit="%", start=_iso(state.sowing_p50), end=as_of,
                        support="village", category="impact", evidence="weather", method_version=engine,
                        source="village water balance (CHIRPS rain, ERA5-Land ET0)", awc_mm=w.get("awc_mm"),
                        awc_evidence=soil_ev))
        out.append(_sig("moisture_adequacy_4w", w.get("mai_4w_pct"), unit="%", end=as_of, support="village",
                        category="impact", evidence="weather", method_version=engine,
                        source="village water balance, last 28 days"))
    # Village drought panel
    for key, ind in (((baseline.drought if baseline else None) or {}).get("indicators") or {}).items():
        exposure = key in ("rain_deviation_pct", "spi_1", "spi_3", "dry_spell_days")
        out.append(_sig(key, ind.get("value"), unit=ind.get("unit"), end=_iso(baseline.as_of), support="village",
                        category="exposure" if exposure else "impact", status=ind.get("status"),
                        evidence="weather" if exposure else ("satellite" if key == "vci_pct" else "weather"),
                        source=ind.get("source"), knowledge_level=ind.get("knowledge_status"),
                        method_version=engine, note=ind.get("note")))
    # Alerts
    for a in alerts:
        ev = a.evidence or {}
        cat = "risk_window" if a.type in RISK_TYPES else "exposure" if a.type in EXPOSURE_TYPES else "condition"
        out.append(_sig(a.type, a.agent or a.type, start=_iso(a.starts), end=_iso(a.expires), category=cat,
                        status=a.severity, evidence=ev.get("tier"), source=ev.get("source") or a.rule_id,
                        knowledge_level=ev.get("rule_status"), method_version=engine, alert_id=a.alert_id,
                        stage=a.stage, impact=(ev.get("impact") or {}).get("impact_observed"),
                        forecast=bool(ev.get("forecast")), note=a.note))
    return out


def envelope(parcel, state, alerts: list, baseline=None) -> dict:
    return {"version": ENVELOPE_VERSION, "parcel_id": parcel.parcel_id if parcel else None,
            "as_of": _iso(state.as_of) if state else None,
            "signals": signals_for(parcel, state, alerts, baseline),
            "note": "Signals and evidence for the partner's own advice; risk windows are never detections."}
