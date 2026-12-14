"""P6: signal envelope (S8 + S15), exposure -> impact (S16) and signed alert.created webhooks (WP8)."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from fi_platform.storage import (Alert, Lgd, Parcel, ParcelSeasonState, VillageBaseline, WebhookSubscription,
                                 memory_storage)
from farm_monitoring import impact, signals, webhooks as wh
from farm_monitoring import api as fm_api

GEOM = {"type": "Polygon", "coordinates": [[[70.80, 22.30], [70.801, 22.30], [70.801, 22.301], [70.80, 22.301],
                                            [70.80, 22.30]]]}
D0 = date(2027, 1, 10)


@pytest.fixture(autouse=True)
def _fake_dns(monkeypatch):
    """No network in tests: the *.example hosts resolve to a public address."""
    table = {"client.example": ["93.184.216.34"], "x.example": ["93.184.216.34"]}
    monkeypatch.setattr(wh, "_resolve", lambda host, port: table.get(host, []))


def _alert(pid="pcl_a", kind="heat_stress_window", start=D0, days=3, **ev):
    return Alert(parcel_id=pid, type=kind, severity="moderate", starts=start, expires=start + timedelta(days=days + 3),
                 rule_id="WHT-HEAT", agent="terminal heat", stage="grain fill",
                 evidence={"end": (start + timedelta(days=days)).isoformat(), **ev})


# ── webhooks ───────────────────────────────────────────────────────────────
class FakeSender:
    def __init__(self, codes):
        self.codes, self.calls = list(codes), []

    def __call__(self, url, body, headers):
        self.calls.append((url, body, headers))
        code = self.codes.pop(0) if self.codes else 200
        return (code, None if code and 200 <= code < 300 else f"HTTP {code}")


def _hook(store, created=None):
    h = WebhookSubscription(tenant="t1", url="https://client.example/hooks", secret=wh.new_secret())
    if created:
        h = h.model_copy(update={"created_at": created})
    return store.webhooks.put(h)


def test_signature_round_trip_and_url_rules(monkeypatch):
    body = b'{"a":1}'
    sig = wh.sign("whsec_0123456789abcdef", "1700000000", body)
    assert sig.startswith("sha256=") and wh.verify("whsec_0123456789abcdef", "1700000000", body, sig)
    assert not wh.verify("whsec_0123456789abcdef", "1700000001", body, sig)
    assert wh.check_url("https://client.example/x")
    for bad in ("http://client.example/x", "ftp://x.example", "https://10.0.0.5/x", "https://127.0.0.1/x"):
        with pytest.raises(wh.WebhookUrlError):
            wh.check_url(bad)
    monkeypatch.setenv(wh.ALLOW_HTTP_ENV, "1")
    assert wh.check_url("http://localhost:9000/hook")


def test_delivery_is_signed_idempotent_and_retried():
    store = memory_storage()
    hook = _hook(store)
    alert = _alert()
    store.alerts.add(alert)
    sender = FakeSender([500, 200])
    out = wh.dispatch_alerts(store, "t1", [alert], sender=sender, sleep=lambda s: None)
    assert out["delivered"] == 1 and len(sender.calls) == 2
    url, body, headers = sender.calls[-1]
    assert headers["X-FI-Event-Id"] == alert.alert_id and headers["X-FI-Event"] == "alert.created"
    assert wh.verify(hook.secret, headers["X-FI-Timestamp"], body, headers["X-FI-Signature"])
    payload = json.loads(body)
    assert payload["event_id"] == alert.alert_id and "never a detection" in payload["note"]
    assert store.alerts.get(alert.alert_id).delivered_at is not None
    again = FakeSender([200])
    wh.dispatch_alerts(store, "t1", [alert], sender=again, sleep=lambda s: None)
    assert again.calls == []                                   # delivered once, never resent
    d = store.deliveries.for_tenant("t1")[0]
    assert (d.status, d.attempts, d.last_status_code) == ("delivered", 2, 200)


def test_failures_stay_pending_then_fail():
    store = memory_storage()
    _hook(store)
    alert = _alert()
    store.alerts.add(alert)
    first = wh.dispatch_alerts(store, "t1", [alert], sender=FakeSender([503] * 3), sleep=lambda s: None)
    assert first["pending"] == 1 and store.alerts.get(alert.alert_id).delivered_at is None
    store.parcels.put(Parcel(parcel_id="pcl_a", tenant="t1", geometry=GEOM))
    second = wh.dispatch_pending(store, "t1", sender=FakeSender([503] * 3), sleep=lambda s: None)
    assert second["failed"] == 1
    d = store.deliveries.for_tenant("t1")[0]
    assert d.status == "failed" and d.attempts == wh.MAX_ATTEMPTS


def test_a_new_webhook_does_not_replay_history():
    store = memory_storage()
    old = _alert()
    store.alerts.add(old)
    _hook(store, created=datetime.now(timezone.utc) + timedelta(seconds=5))
    sender = FakeSender([200])
    assert wh.dispatch_alerts(store, "t1", [old], sender=sender, sleep=lambda s: None)["delivered"] == 0
    assert sender.calls == []


# ── exposure -> impact, evidence tier ───────────────────────────────────────
LOOKS_OK = [{"date": (D0 + timedelta(days=8)).isoformat(), "class": "healthy", "z": {"ndvi": 0.1}}]
LOOKS_BAD = [{"date": (D0 + timedelta(days=8)).isoformat(), "class": "moderate", "type": "Water stress",
              "z": {"ndvi": -1.6}}]


def test_impact_states():
    end = D0 + timedelta(days=3)
    f = lambda looks, as_of, **kw: impact.impact_of("heat_stress_window", D0, end, looks, as_of, **kw)["impact_observed"]  # noqa: E731
    assert f(LOOKS_BAD, D0 + timedelta(days=30)) == "yes"
    assert f(LOOKS_OK, D0 + timedelta(days=30)) == "no"
    assert f([], D0 + timedelta(days=10)) == "not_seen_yet"
    assert f([], D0 + timedelta(days=60)) == "not_seen"
    assert f(LOOKS_BAD, D0 + timedelta(days=30), village_context=True) == "not_assessed"
    assert impact.impact_of("heat", D0, end, [], D0, forecast=True)["impact_observed"] == "pending"
    assert impact.impact_of("pest_risk_window", D0, end, LOOKS_BAD, D0 + timedelta(days=30)) is None   # never for pests


def test_refresh_adds_tier_and_impact():
    alerts = [_alert(), _alert(kind="pest_risk_window", start=D0 + timedelta(days=1))]
    changed = {a.type: a for a in impact.refresh(alerts, LOOKS_BAD, D0 + timedelta(days=30),
                                                 village_context=False, stage_from_canopy=True)}
    assert changed["heat_stress_window"].evidence["tier"] == "satellite+weather"
    assert changed["heat_stress_window"].evidence["impact"]["impact_observed"] == "yes"
    assert "impact" not in changed["pest_risk_window"].evidence
    assert impact.evidence_tier("heavy_rain", forecast=True, stage_from_canopy=True) == "weather (forecast)"
    assert impact.evidence_tier("pest_risk_window", forecast=False, stage_from_canopy=False) == "weather"


# ── signal envelope and endpoints ──────────────────────────────────────────
@pytest.fixture()
def world():
    store = memory_storage()
    p = store.parcels.put(Parcel(parcel_id="pcl_a", tenant="t1", geometry=GEOM, declared_crop="Wheat",
                                 lgd=Lgd(state="Gujarat", district="Rajkot", village="Khambha"),
                                 pixel_class="field_map"))
    state = ParcelSeasonState(parcel_id="pcl_a", season="rabi", year=2026, as_of=D0 + timedelta(days=30), run_id="r1",
                              crop_declared="Wheat", sowing_p10=date(2026, 11, 10), sowing_p50=date(2026, 11, 15),
                              sowing_p90=date(2026, 11, 20), stage="grain fill", das=86,
                              sowing_model={"used": True}, looks=LOOKS_BAD,
                              knowledge={"crops": {"Wheat": {"readiness": "L1"}}},
                              phenology_clock={"clock": "das", "base_temp_c": 0.0, "gdd_since_sowing": 1500,
                                               "sowing": "2026-11-15"},
                              water={"wrsi_pct": 72.0, "mai_4w_pct": 48.0, "awc_mm": 130.0, "awc_scope": "soil_map"},
                              versions={"engine": "raster_v1"})
    store.states.put(state)
    a = _alert(tier="satellite+weather", impact={"impact_observed": "yes"})
    store.alerts.add(a)
    store.baselines.put(VillageBaseline(village_key="gujarat|rajkot|khambha", lgd=p.lgd, season="rabi", year=2026,
                                        as_of=state.as_of, run_id="r1",
                                        drought={"indicators": {"spi_3": {"value": -1.2, "status": "watch",
                                                                          "unit": "SPI", "source": "MCKEE-1993-SPI",
                                                                          "knowledge_status": "draft"}}}))
    return store, p


def test_envelope_says_what_each_value_is(world):
    store, p = world
    env = fm_api.parcel_signals("pcl_a", x_tenant="t1", store=store)
    by = {s["indicator"]: s for s in env["signals"]}
    keys = {"indicator", "value", "unit", "period", "support", "category", "status", "confidence", "evidence",
            "source", "knowledge_level", "method_version", "note"}
    assert all(keys <= set(s) for s in env["signals"])
    assert by["sowing_date"]["confidence"] == "high" and by["sowing_date"]["evidence"] == "satellite"
    assert by["crop_health_vs_cohort"]["value"] == "moderate" and by["crop_health_vs_cohort"]["knowledge_level"] is None
    assert by["spi_3"]["support"] == "village" and by["spi_3"]["category"] == "exposure" and by["spi_3"]["status"] == "watch"
    assert by["water_adequacy_wrsi"]["support"] == "village" and by["water_adequacy_wrsi"]["awc_evidence"] == "soil map"
    heat = by["heat_stress_window"]
    assert heat["category"] == "exposure" and heat["impact"] == "yes" and heat["evidence"] == "satellite+weather"
    assert env["version"] == signals.ENVELOPE_VERSION


def test_village_context_health_is_withheld(world):
    store, p = world
    store.parcels.put(p.model_copy(update={"pixel_class": "village_context"}))
    st = store.states.latest("pcl_a")
    store.states.put(st.model_copy(update={"pixel_class": "village_context"}))
    env = fm_api.parcel_signals("pcl_a", x_tenant="t1", store=store)
    h = next(s for s in env["signals"] if s["indicator"] == "crop_health_vs_cohort")
    assert h["value"] is None and h["status"] == "withheld"


def test_webhook_endpoints_show_the_secret_once(world, monkeypatch):
    store, _ = world
    with pytest.raises(Exception):
        fm_api.create_webhook(fm_api.WebhookIn(url="http://insecure.example/x"), x_tenant="t1", store=store)
    created = fm_api.create_webhook(fm_api.WebhookIn(url="https://client.example/hook"), x_tenant="t1", store=store)
    assert created["secret"].startswith("whsec_")
    listed = fm_api.list_webhooks(x_tenant="t1", store=store)["webhooks"]
    assert "secret" not in listed[0] and listed[0]["secret_hint"].endswith("…")
    assert fm_api.list_webhooks(x_tenant="other", store=store)["count"] == 0
    ping = fm_api.test_webhook(created["webhook_id"], x_tenant="t1", store=store, sender=FakeSender([204]))
    assert ping["status"] == "delivered" and ping["event_type"] == "ping"
    log = fm_api.webhook_deliveries(status=None, limit=50, x_tenant="t1", store=store)
    assert log["count"] == 1
    fm_api.delete_webhook(created["webhook_id"], x_tenant="t1", store=store)
    assert fm_api.list_webhooks(x_tenant="t1", store=store)["webhooks"][0]["active"] is False
