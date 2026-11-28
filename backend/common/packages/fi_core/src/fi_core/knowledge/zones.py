"""Where a parcel sits in the knowledge fallback chain.

Zones are NARP agro-climatic zones where mapped, or a provisional region-level
grouping (``kind = provisional_region``) where the NARP mapping is not yet
sourced. Districts are matched by (state, district) name until LGD codes are
loaded; the ``lgd_district`` column is carried for that switch.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


def _norm(s: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").casefold())


@dataclass(frozen=True)
class Zone:
    zone_id: str
    name: str
    kind: str                 # narp | provisional_region
    state: str
    region: str               # Planning Commission agro-climatic region
    source: str
    status: str


@dataclass(frozen=True)
class Location:
    """The scopes a parcel falls under, most specific first."""

    state: Optional[str]
    region: Optional[str]
    zone_id: Optional[str]
    taluka_scope: Optional[str]      # "<zone_id>/<taluka>" when a taluka override applies
    matched_by: str                  # zone_id | taluka | district | state | none

    def scopes(self) -> list[tuple[str, str]]:
        """(level, scope_id) from general to specific, national first."""
        out = [("national", "national")]
        if self.region:
            out.append(("region", self.region))
        if self.state:
            out.append(("state", self.state))
        if self.zone_id:
            out.append(("zone", self.zone_id))
        if self.taluka_scope:
            out.append(("taluka", self.taluka_scope))
        return out


class Zones:
    def __init__(self, zones: list[Zone], district_rows: list[dict]):
        self.by_id = {z.zone_id: z for z in zones}
        if len(self.by_id) != len(zones):
            raise ValueError("duplicate zone_id in zones.csv")
        self._district: dict[tuple[str, str], str] = {}
        self._taluka: dict[tuple[str, str, str], str] = {}
        self._state_names = {_norm(z.state): z.state for z in zones}
        for row in district_rows:
            zid = row["zone_id"]
            if zid not in self.by_id:
                raise ValueError(f"district map points at unknown zone {zid!r}")
            st = _norm(row["state"])
            names = [row["district"], *[a for a in (row.get("district_aliases") or "").split("|") if a]]
            taluka = (row.get("taluka") or "").strip()
            for n in names:
                if taluka:
                    self._taluka[(st, _norm(n), _norm(taluka))] = zid
                else:
                    key = (st, _norm(n))
                    if key in self._district and self._district[key] != zid:
                        raise ValueError(f"district {n!r} mapped to two zones")
                    self._district[key] = zid

    @classmethod
    def load(cls, zones_csv: Path, district_csv: Path) -> "Zones":
        with zones_csv.open(encoding="utf-8", newline="") as f:
            zones = [Zone(**{k: (v or "").strip() for k, v in r.items()}) for r in csv.DictReader(f)]
        with district_csv.open(encoding="utf-8", newline="") as f:
            rows = [{k: (v or "").strip() for k, v in r.items()} for r in csv.DictReader(f)]
        return cls(zones, rows)

    def locate(self, *, zone_id: Optional[str] = None, state: Optional[str] = None,
               district: Optional[str] = None, taluka: Optional[str] = None) -> Location:
        if zone_id:
            z = self.by_id.get(zone_id)
            if z is None:
                raise KeyError(f"unknown zone_id {zone_id!r}")
            return Location(z.state, z.region, z.zone_id, None, "zone_id")
        st = _norm(state)
        if taluka and district:
            zid = self._taluka.get((st, _norm(district), _norm(taluka)))
            if zid:
                z = self.by_id[zid]
                return Location(z.state, z.region, zid, f"{zid}/{taluka.strip()}", "taluka")
        if district:
            zid = self._district.get((st, _norm(district)))
            if zid:
                z = self.by_id[zid]
                return Location(z.state, z.region, zid, None, "district")
        canon_state = self._state_names.get(st) if st else None
        if canon_state:
            return Location(canon_state, None, None, None, "state")
        return Location(state.strip() if state else None, None, None, None, "none")
