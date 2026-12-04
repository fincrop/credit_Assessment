"""Readable farm names (TG_Farm_001 ...) and the editable farmer name."""
from __future__ import annotations

from fastapi import Response
from shapely.geometry import box, mapping

from fi_platform.storage import Parcel, memory_storage

from farm_monitoring import api as parcels_api
from farm_monitoring.registry.farm_code import backfill_farm_codes, state_prefix
from farm_monitoring.registry.service import RegistrationRequest, register_parcel

DEG = 1 / 111_320.0


def _plot(i):
    x0 = 78.0 + i * 0.01
    return mapping(box(x0, 17.0, x0 + 80 * DEG, 17.0 + 80 * DEG))


def _register(store, i, state, **kw):
    return register_parcel(RegistrationRequest(geometry=_plot(i), area_ha=0.64, lgd={"state": state, "district": "D"},
                                               **kw), store).parcel


def test_state_prefixes():
    assert state_prefix("Telangana") == "TG"
    assert state_prefix("tamil nadu") == "TN"
    assert state_prefix("Jammu & Kashmir") == "JK"
    assert state_prefix("GJ") == "GJ"
    assert state_prefix(None) == "IN" and state_prefix("Atlantis") == "IN"


def test_codes_count_per_state_and_carry_the_farmer_name():
    store = memory_storage()
    a = _register(store, 0, "Telangana", farmer_name="  Ramesh  ")
    b = _register(store, 1, "Telangana")
    c = _register(store, 2, "Gujarat")
    assert (a.farm_code, b.farm_code, c.farm_code) == ("TG_Farm_001", "TG_Farm_002", "GJ_Farm_001")
    assert a.farmer_name == "Ramesh" and b.farmer_name is None


def test_codes_are_per_tenant():
    store = memory_storage()
    _register(store, 0, "Telangana")
    other = register_parcel(RegistrationRequest(tenant="t2", geometry=_plot(1), area_ha=0.64,
                                                lgd={"state": "Telangana"}), store).parcel
    assert other.farm_code == "TG_Farm_001"


def test_backfill_numbers_old_parcels_oldest_first_after_existing_codes():
    store = memory_storage()
    _register(store, 0, "Telangana")                                   # TG_Farm_001
    old = [store.parcels.put(Parcel(geometry=_plot(5 + i), lgd={"state": "Telangana"})) for i in range(2)]
    assert backfill_farm_codes(store, "default") == 2
    codes = sorted(store.parcels.get(p.parcel_id).farm_code for p in old)
    assert codes == ["TG_Farm_002", "TG_Farm_003"]
    assert backfill_farm_codes(store, "default") == 0


def test_endpoints_backfill_on_read_and_patch_the_farmer_name():
    store = memory_storage()
    p = store.parcels.put(Parcel(geometry=_plot(0), lgd={"state": "Maharashtra"}))
    assert parcels_api.read_parcel(p.parcel_id, x_tenant=None, store=store)["farm_code"] == "MH_Farm_001"
    out = parcels_api.update_parcel(p.parcel_id, parcels_api.FarmerIn(farmer_name="Sita Devi"), x_tenant=None,
                                    store=store)
    assert out["farmer_name"] == "Sita Devi" and out["farm_code"] == "MH_Farm_001"
    cleared = parcels_api.update_parcel(p.parcel_id, parcels_api.FarmerIn(farmer_name=" "), x_tenant=None, store=store)
    assert cleared["farmer_name"] is None


def test_create_endpoint_returns_the_code():
    store = memory_storage()
    body = parcels_api.ParcelIn(geometry=_plot(0), area_ha=0.64, state="Telangana", farmer_name="Ravi")
    r = parcels_api.create_parcel(body, Response(), verify=False, x_tenant=None, store=store,
                                  land_cover=None, suggester=None)
    assert r["farm_code"] == "TG_Farm_001" and r["farmer_name"] == "Ravi"
