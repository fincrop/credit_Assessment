"""Readable farm names: ``<STATE>_Farm_<NNN>``, e.g. ``TG_Farm_001`` for the first farm in Telangana.

``parcel_id`` stays the stable key used by runs, rasters and alerts; ``farm_code`` is what
people read. Codes are unique per tenant and numbered per state in registration order.
The state prefix is the state's two-letter code as used on Indian vehicle registrations
(TG Telangana, TN Tamil Nadu, GJ Gujarat ...); a parcel without a known state gets ``IN``.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from fi_platform.storage import Parcel, Storage

STATE_CODES = {
    "andaman and nicobar islands": "AN", "andhra pradesh": "AP", "arunachal pradesh": "AR",
    "assam": "AS", "bihar": "BR", "chandigarh": "CH", "chhattisgarh": "CG",
    "dadra and nagar haveli and daman and diu": "DH", "delhi": "DL", "nct of delhi": "DL",
    "goa": "GA", "gujarat": "GJ", "haryana": "HR", "himachal pradesh": "HP",
    "jammu and kashmir": "JK", "jharkhand": "JH", "karnataka": "KA", "kerala": "KL",
    "ladakh": "LA", "lakshadweep": "LD", "madhya pradesh": "MP", "maharashtra": "MH",
    "manipur": "MN", "meghalaya": "ML", "mizoram": "MZ", "nagaland": "NL", "odisha": "OD",
    "orissa": "OD", "puducherry": "PY", "pondicherry": "PY", "punjab": "PB", "rajasthan": "RJ",
    "sikkim": "SK", "tamil nadu": "TN", "telangana": "TG", "tripura": "TR",
    "uttar pradesh": "UP", "uttarakhand": "UK", "uttaranchal": "UK", "west bengal": "WB",
}
UNKNOWN = "IN"
_CODE = re.compile(r"^([A-Z]{2})_Farm_(\d+)$")


def state_prefix(state: Optional[str]) -> str:
    if not state:
        return UNKNOWN
    key = re.sub(r"[^a-z ]", " ", state.lower().replace("&", " and "))
    key = re.sub(r"\s+", " ", key).strip()
    if key in STATE_CODES:
        return STATE_CODES[key]
    if len(key) == 2 and key.upper() in STATE_CODES.values():   # already a code
        return key.upper()
    return UNKNOWN


def format_code(prefix: str, n: int) -> str:
    return f"{prefix}_Farm_{n:03d}"


def _highest(parcels: Iterable[Parcel]) -> dict[str, int]:
    top: dict[str, int] = {}
    for p in parcels:
        m = _CODE.match(p.farm_code or "")
        if m:
            top[m.group(1)] = max(top.get(m.group(1), 0), int(m.group(2)))
    return top


def _tenant_parcels(store: Storage, tenant: str) -> list[Parcel]:
    return store.parcels.for_tenant(tenant, limit=1_000_000)


def next_farm_code(store: Storage, tenant: str, state: Optional[str]) -> str:
    """The next free code for this state in the tenant (numbers are never reused)."""
    prefix = state_prefix(state)
    return format_code(prefix, _highest(_tenant_parcels(store, tenant)).get(prefix, 0) + 1)


def backfill_farm_codes(store: Storage, tenant: str) -> int:
    """Give every parcel of the tenant without a code one, oldest first. Returns how many."""
    parcels = _tenant_parcels(store, tenant)
    missing = sorted((p for p in parcels if not p.farm_code),
                     key=lambda p: (p.created_at, p.parcel_id))
    if not missing:
        return 0
    top = _highest(parcels)
    for p in missing:
        prefix = state_prefix(p.lgd.state)
        top[prefix] = top.get(prefix, 0) + 1
        store.parcels.put(p.model_copy(update={"farm_code": format_code(prefix, top[prefix])}))
    return len(missing)
