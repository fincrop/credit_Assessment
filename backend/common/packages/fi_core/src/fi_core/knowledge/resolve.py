"""Resolve crop knowledge for one parcel: most specific pack wins, block by block.

    lib = default_library()
    rp = lib.resolve("cotton", state="Gujarat", district="Rajkot", sowing_date=date(2027, 6, 24))
    rp.readiness            # "L1" .. "L3" (L4 needs a validation record), "L0" = abstain
    rp.block("calendar")    # merged dict, with the source/status of the scope that answered
    rp.block_scope["curves"]

Merge rule: scopes run general -> specific (national, region, state, zone,
taluka). Within a scope, ``common`` blocks apply first, then the season's
blocks. A more specific block overrides a less specific one field by field; a
curve is replaced whole. The ``source``/``status`` of a merged block are those
of the most specific scope that touched it.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Optional

import yaml

from fi_core.knowledge.aliases import Aliases
from fi_core.knowledge.schema import (
    BLOCK_NAMES, LEVEL_RANK, REQUIRED_BLOCKS, Blocks, Pack, Status,
)
from fi_core.knowledge.zones import Location, Zones

# The zone every legacy caller (no location given) resolves to, so that code
# routed through the library behaves exactly as the hard-coded Marathwada
# constants did. New callers must pass a location.
LEGACY_DEFAULT_ZONE = "MH-marathwada"

_META_KEYS = ("source", "status", "note")


class AmbiguousSeason(ValueError):
    pass


@dataclass(frozen=True)
class ResolvedPack:
    crop: Optional[str]                       # canonical key; None when the name is unknown
    requested_crop: Optional[str]
    season: Optional[str]
    location: Location
    blocks: dict = field(default_factory=dict)          # name -> merged plain dict
    block_scope: dict = field(default_factory=dict)     # name -> "level:scope_id" that answered last
    risk_rules: tuple = ()
    readiness: str = "L0"
    readiness_reason: str = ""
    scopes_used: tuple = ()                   # pack keys that contributed, general -> specific
    version: str = ""

    def block(self, name: str) -> Optional[dict]:
        return self.blocks.get(name)

    @property
    def abstain(self) -> bool:
        return self.readiness == "L0"


def _month_start(y: int, m: int) -> date:
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return date(y, m, 1)


def _span(y: int, months: tuple[int, int]) -> tuple[date, date]:
    a, b = months
    end_year = y if b >= a else y + 1
    return _month_start(y, a), _month_start(end_year, b + 1) - timedelta(days=1)


class Library:
    """All packs, zones and aliases, validated at load."""

    def __init__(self, packs: list[Pack], zones: Zones, aliases: Aliases):
        self.zones = zones
        self.aliases = aliases
        self._packs: dict[tuple[str, str, str], Pack] = {}
        for p in packs:
            key = (p.crop, p.level, p.scope_id)
            if key in self._packs:
                raise ValueError(f"duplicate pack {p.key}")
            if aliases.canonical_name(p.crop) != p.crop:
                raise ValueError(f"pack crop {p.crop!r} is not a canonical crop key")
            if p.level == "zone" and p.scope_id not in zones.by_id:
                raise ValueError(f"pack {p.key} names unknown zone")
            self._packs[key] = p

    @classmethod
    def load(cls, data_dir: Path) -> "Library":
        aliases = Aliases.load(data_dir / "aliases.yaml")
        zones = Zones.load(data_dir / "zones" / "zones.csv", data_dir / "zones" / "district_zone_map.csv")
        packs = []
        for path in sorted((data_dir / "packs").rglob("*.yaml")):
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            try:
                packs.append(Pack.model_validate(raw))
            except Exception as exc:  # noqa: BLE001 - name the file in the error
                raise ValueError(f"invalid pack {path.relative_to(data_dir)}: {exc}") from exc
        return cls(packs, zones, aliases)

    @property
    def packs(self) -> list[Pack]:
        return list(self._packs.values())

    def crops(self) -> list[str]:
        return sorted({k[0] for k in self._packs})

    # ------------------------------------------------------------------ resolve
    def resolve(self, crop: Optional[str], *, zone_id: Optional[str] = None,
                state: Optional[str] = None, district: Optional[str] = None,
                taluka: Optional[str] = None, season: Optional[str] = None,
                sowing_date: Optional[date] = None, as_of: Optional[date] = None,
                validated: bool = False) -> ResolvedPack:
        canon = self.aliases.canonical_name(crop)
        location = self.zones.locate(zone_id=zone_id, state=state, district=district, taluka=taluka)
        if canon is None:
            return ResolvedPack(None, crop, season, location,
                                readiness="L0", readiness_reason="unknown_crop")

        chain = [self._packs[(canon, lvl, sid)] for lvl, sid in location.scopes()
                 if (canon, lvl, sid) in self._packs]
        if not chain:
            return ResolvedPack(canon, crop, season, location,
                                readiness="L0", readiness_reason="crop_not_in_library")

        # A perennial crop has one season whatever was asked for.
        season = "perennial" if all(p.perennial for p in chain) else \
            (season or self._infer_season(chain, sowing_date or as_of))
        # An explicit "perennial" request is only an answer for a perennial crop: an annual
        # (potato asked for as perennial) must say so, not borrow perennial treatment.
        perennial_crop = all(p.perennial for p in chain)
        if not any(season in p.seasons for p in chain) and not (season == "perennial" and perennial_crop):
            return ResolvedPack(canon, crop, season, location,
                                readiness="L0", readiness_reason="season_not_in_library")

        blocks: dict[str, dict] = {}
        scope_of: dict[str, str] = {}
        owners: dict[str, dict] = {}
        rules_by_id: dict[str, dict] = {}
        scale = 1.0
        used: list[str] = []
        for pack in chain:
            touched = False
            for b in (pack.common, pack.seasons.get(season)):
                if b is None:
                    continue
                touched |= self._apply(b, pack, blocks, scope_of, owners)
                if b.risk_rules is not None:
                    # Merged by rule id: a more specific scope restates or
                    # retunes one rule without dropping the general ones.
                    for rule in b.risk_rules:
                        d = rule.model_dump(mode="json", exclude_none=True)
                        d["scope"] = f"{pack.level}:{pack.scope_id}"
                        rules_by_id[rule.id] = d
                    touched = True
                if b.deltas is not None and b.deltas.season_scale:
                    scale *= b.deltas.season_scale
                    touched = True
            if touched:
                used.append(pack.key)
        if scale != 1.0:
            _apply_season_scale(blocks, scale)
        risk_rules = tuple(rules_by_id.values())

        readiness, reason = _readiness(blocks, owners, validated)
        version = hashlib.sha256(json.dumps(
            {"crop": canon, "season": season, "blocks": blocks, "risk_rules": risk_rules},
            sort_keys=True, default=str).encode()).hexdigest()[:16]
        return ResolvedPack(canon, crop, season, location, blocks, scope_of, risk_rules,
                            readiness, reason, tuple(used), version)

    @staticmethod
    def _apply(b: Blocks, pack: Pack, blocks: dict, scope_of: dict, owners: dict) -> bool:
        """Merge b's blocks; remember which (level, status) set each field last."""
        touched = False
        for name in BLOCK_NAMES:
            blk = getattr(b, name)
            if blk is None:
                continue
            data = blk.model_dump(mode="json", exclude_none=True)
            blocks.setdefault(name, {}).update(data)
            field_owner = owners.setdefault(name, {})
            for k in data:
                if k not in _META_KEYS:
                    field_owner[k] = (pack.level, Status(data["status"]))
            scope_of[name] = f"{pack.level}:{pack.scope_id}"
            touched = True
        return touched

    @staticmethod
    def _infer_season(chain: list[Pack], when: Optional[date]) -> str:
        if all(p.perennial for p in chain):
            return "perennial"
        windows: dict[str, tuple[int, int]] = {}
        for p in chain:
            for name, b in p.seasons.items():
                if b.calendar and b.calendar.sow_months:
                    windows[name] = b.calendar.sow_months
            if p.common.calendar and p.common.calendar.sow_months:
                for name in p.seasons:
                    windows.setdefault(name, p.common.calendar.sow_months)
        names = sorted({s for p in chain for s in p.seasons})
        if len(names) == 1:
            return names[0]
        if when is None or not windows:
            raise AmbiguousSeason(f"crop has seasons {names}; pass season= or a date")
        best = None
        for name, months in windows.items():
            for y in (when.year - 1, when.year):
                s0, s1 = _span(y, months)
                dist = 0 if s0 <= when <= s1 else min(abs((s0 - when).days), abs((when - s1).days))
                if best is None or dist < best[0]:
                    best = (dist, name)
        return best[1]


def _apply_season_scale(blocks: dict, k: float) -> None:
    cal = blocks.get("calendar")
    if cal and "season_days" in cal:
        cal["season_days"] = [int(round(d * k)) for d in cal["season_days"]]
    curve = (blocks.get("curves") or {}).get("ndvi")
    if curve and not curve.get("perennial"):
        curve["t_rise"] = curve["t_rise"] * k
        curve["t_fall"] = curve["t_fall"] * k
    hv = blocks.get("harvest")
    if hv:
        for key in ("first_pick_das", "last_pick_das"):
            if key in hv:
                hv[key] = int(round(hv[key] * k))


def _readiness(blocks: dict, owners: dict, validated: bool) -> tuple[str, str]:
    """Weakest field wins: a block is only as local and as reviewed as its
    least local, least reviewed field."""
    missing = [n for n in REQUIRED_BLOCKS if n not in blocks]
    if missing:
        return "L0", "missing_required_blocks:" + ",".join(missing)
    fields = [owner for n in REQUIRED_BLOCKS for owner in owners.get(n, {}).values()]
    if not fields:
        return "L0", "required_blocks_empty"
    weakest = min((s for _, s in fields), key=lambda s: s.rank)
    local = all(LEVEL_RANK[lvl] >= LEVEL_RANK["state"] for lvl, _ in fields)
    if not local:
        return "L1", "required_blocks_not_local"
    if weakest.rank >= Status.calibrated.rank:
        return ("L4", "validated") if validated else ("L3", "calibrated")
    if weakest.rank >= Status.reviewed.rank:
        return "L2", "reviewed"
    return "L1", f"weakest_status:{weakest.value}"


@lru_cache(maxsize=1)
def default_library() -> Library:
    from fi_knowledge import DATA_DIR
    return Library.load(DATA_DIR)


def resolve(crop: Optional[str], **kw) -> ResolvedPack:
    return default_library().resolve(crop, **kw)
