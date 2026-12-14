"""Deferred fixes D-1, D-2 and D-5 (docs/deep-research-report-reviewed.md §11.5)."""
from __future__ import annotations

import socket
from datetime import date

import pytest

from fi_platform.storage import Lgd, Parcel, ParcelSeasonState, VillageBaseline
from farm_monitoring import webhooks as wh
from farm_monitoring.baseline_scope import cohort_from_rows, member_row, scoped_baseline
from farm_monitoring.state_updater import cohort_summary
from request_scope import Scope

GEOM = {"type": "Polygon", "coordinates": [[[70.80, 22.30], [70.801, 22.30], [70.801, 22.301], [70.80, 22.301],
                                            [70.80, 22.30]]]}


# ── D-1: the cohort spread uses the parcel state's (canopy-corrected) sowing ──────────────
def test_cohort_uses_the_corrected_sowing_not_the_declared_one():
    recs = [{"field_id": "a", "crop": "Cotton", "sowing": {"date": "2026-06-28"}},     # declared 28 Jun
            {"field_id": "b", "crop": "Cotton", "sowing": {"date": "2026-06-10"}}]
    plain = cohort_summary(recs)
    fixed = cohort_summary(recs, {"a": date(2026, 6, 6)})                              # canopy says 6 Jun
    assert plain["Cotton"]["sowing"]["p90"] == "2026-06-28"
    assert fixed["Cotton"]["sowing"]["p10"] == "2026-06-06" and fixed["Cotton"]["sowing"]["p90"] == "2026-06-10"


# ── D-2: the cohort is scoped to the caller's parcels; village context is not ──────────────
def _rows():
    def row(pid, org, who, crop, sow, agents=()):
        p = Parcel(parcel_id=pid, tenant="default", geometry=GEOM, declared_crop=crop, org_id=org, registered_by=who)
        st = ParcelSeasonState(parcel_id=pid, season="kharif", year=2026, as_of=date(2026, 9, 1), run_id="r",
                               sowing_p50=date.fromisoformat(sow))
        return member_row(p, st, {"crop": crop, "stage": "flowering", "status": "confirmed",
                                  "stress": {"latest_class": "healthy"}},
                          [{"agent": a, "active": True} for a in agents])
    return [row("p1", "orgA", "u1", "Cotton", "2026-06-10", ["whitefly"]),
            row("p2", "orgA", "u2", "Cotton", "2026-06-20"),
            row("p3", "orgB", "u3", "Groundnut", "2026-07-01", ["leaf spot"])]


def _baseline(members):
    return VillageBaseline(village_key="gj:amreli:rajula", lgd=Lgd(state="Gujarat"), season="kharif", year=2026,
                           as_of=date(2026, 9, 1), run_id="r", parcel_count=3,
                           village_condition={"status": "near_normal"}, drought={"indicators": {}},
                           cohort={"Cotton": {"n": 2}, "Groundnut": {"n": 1}}, members=members)


def test_org_head_sees_only_its_organisations_cohort():
    out = scoped_baseline(_baseline(_rows()), Scope(org="orgA"))
    assert out["parcel_count"] == 2 and set(out["cohort"]) == {"Cotton"}
    assert out["risk_summary"]["active_by_agent"] == {"whitefly": 1}
    assert out["village_condition"] == {"status": "near_normal"}        # village context for everyone
    assert "members" not in out and out["cohort_scope"] == "yours"


def test_field_executive_sees_only_own_parcels_and_super_admin_all():
    mine = scoped_baseline(_baseline(_rows()), Scope(org="orgA", user="u2"))
    assert mine["parcel_count"] == 1 and mine["cohort"]["Cotton"]["sowing"]["p50"] == "2026-06-20"
    everyone = scoped_baseline(_baseline(_rows()), Scope())
    assert everyone["parcel_count"] == 3 and everyone["cohort_scope"] == "all"


def test_old_baseline_without_rows_withholds_the_cohort_from_clients():
    old = _baseline([])
    out = scoped_baseline(old, Scope(org="orgB"))
    assert out["cohort"] == {} and out["parcel_count"] is None and out["cohort_scope"] == "withheld"
    assert scoped_baseline(old, Scope())["cohort"] == {"Cotton": {"n": 2}, "Groundnut": {"n": 1}}


def test_cohort_from_rows_counts():
    cohort, n, risk = cohort_from_rows(_rows())
    assert n == 3 and cohort["Cotton"]["n"] == 2 and risk["fields_with_active"] == 2


# ── D-5: webhook hosts must resolve to public addresses, at registration and at send ───────
def test_a_public_name_pointing_to_a_private_address_is_refused():
    def resolve(host, port):
        return {"good.example": ["93.184.216.34"], "rebind.example": ["93.184.216.34", "10.1.2.3"],
                "cgnat.example": ["100.64.1.1"], "mapped.example": ["::ffff:192.168.1.5"]}[host]
    assert wh.public_addresses("good.example", resolve=resolve) == ["93.184.216.34"]
    for host in ("rebind.example", "cgnat.example", "mapped.example"):
        with pytest.raises(wh.WebhookUrlError, match="private"):
            wh.public_addresses(host, resolve=resolve)


def test_check_url_resolves_and_refuses_unresolvable_hosts(monkeypatch):
    def boom(host, port):
        raise socket.gaierror("no such host")
    monkeypatch.setattr(wh, "_resolve", boom)
    with pytest.raises(wh.WebhookUrlError, match="does not resolve"):
        wh.check_url("https://nowhere.example/hook")
    monkeypatch.setattr(wh, "_resolve", lambda h, p: ["172.16.0.9"])
    with pytest.raises(wh.WebhookUrlError, match="private"):
        wh.check_url("https://inside.example/hook")


def test_send_is_blocked_when_dns_turns_private_after_registration(monkeypatch):
    monkeypatch.setattr(wh, "_resolve", lambda h, p: ["93.184.216.34"])
    assert wh.check_url("https://client.example/hook")               # registered while public
    monkeypatch.setattr(wh, "_resolve", lambda h, p: ["127.0.0.1"])   # then the name is pointed inside
    code, err = wh._http_send("https://client.example/hook", b"{}", {})
    assert code is None and err.startswith("blocked:")
