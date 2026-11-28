"""WP1.12: find candidate sources for Knowledge Library packs on KrishiKosh.

KrishiKosh (https://krishikosh.egranth.ac.in) is the national repository of
agricultural university and ICAR theses and reports, served by DSpace 7. Its
public search API is queried by crop x zone x topic. For each hit we keep the
metadata needed to cite it (handle, title, institution, year, type) plus a
relevance score. Abstracts are cached LOCALLY for the reviewer to read; they
are never copied into packs or shipped. Packs only cite the handle.

    python scripts/knowledge/krishikosh_discover.py --crop Cumin --zone saurashtra
    python scripts/knowledge/krishikosh_discover.py --all-saurashtra

Writes
    packages/fi_knowledge/src/fi_knowledge/data/sources/candidates/<zone>/<Crop>.csv
    .cache/krishikosh/<zone>/<Crop>.jsonl        (local only: includes abstracts)

Be polite: one request per second, a descriptive User-Agent, no full-text
downloads.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

ROOT = Path(__file__).resolve().parents[2]
API = "https://krishikosh.egranth.ac.in/server/api/discover/search/objects"
HANDLE_URL = "https://krishikosh.egranth.ac.in/handle/"
USER_AGENT = "fi-knowledge-discovery/0.1 (research; crop parameter sourcing)"
CANDIDATE_DIR = ROOT / "packages" / "fi_knowledge" / "src" / "fi_knowledge" / "data" / "sources" / "candidates"
CACHE_DIR = ROOT / ".cache" / "krishikosh"
MIN_INTERVAL_S = 1.0

# What a pack needs, and the words a thesis uses for it.
TOPICS = {
    "sowing": ["sowing date", "date of sowing", "time of sowing", "sowing window"],
    "phenology": ["phenology", "phenological", "growth stages", "days to flowering", "days to maturity"],
    "gdd": ["growing degree days", "heat units", "thermal time"],
    "crop_model": ["DSSAT", "CROPGRO", "CERES", "InfoCrop", "APSIM", "AquaCrop"],
    "pest_weather": ["population dynamics", "weather parameters", "pest incidence", "disease incidence"],
    "remote_sensing": ["NDVI", "remote sensing", "spectral"],
}

ZONE_TERMS = {
    "saurashtra": ["Saurashtra", "Junagadh", "Rajkot", "Amreli", "Jamnagar", "Bhavnagar", "Porbandar",
                   "Gir Somnath", "Morbi", "Surendranagar", "Botad", "Dwarka"],
    "marathwada": ["Marathwada", "Parbhani", "Aurangabad", "Latur", "Beed", "Nanded", "Jalna",
                   "Osmanabad", "Hingoli"],
}

# Search spellings per canonical crop (the scientific name catches most theses).
CROP_TERMS = {
    "Cotton": ["cotton", "Gossypium"],
    "Groundnut": ["groundnut", "Arachis hypogaea"],
    "Castor": ["castor", "Ricinus communis"],
    "Cumin": ["cumin", "Cuminum cyminum"],
    "Wheat": ["wheat", "Triticum aestivum"],
    "Gram": ["chickpea", "Cicer arietinum"],
}
SAURASHTRA_CROPS = ("Cotton", "Groundnut", "Castor", "Cumin", "Wheat", "Gram")


@dataclass
class Candidate:
    handle: str
    url: str
    title: str
    year: Optional[str]
    authors: list[str]
    advisor: Optional[str]
    publisher: Optional[str]
    item_type: Optional[str]
    subjects: list[str]
    crop: str
    zone: str
    topics: list[str] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    score: float = 0.0
    abstract: str = ""          # local cache only, never written to the shipped CSV


def _first(md: dict, key: str) -> Optional[str]:
    vals = md.get(key) or []
    return (vals[0].get("value") or "").strip() or None if vals else None


def _all(md: dict, key: str) -> list[str]:
    return [(v.get("value") or "").strip() for v in (md.get(key) or []) if (v.get("value") or "").strip()]


def parse_search(payload: dict, crop: str, zone: str, query: str) -> list[Candidate]:
    """Candidates from one DSpace discover/search response."""
    objs = (((payload.get("_embedded") or {}).get("searchResult") or {}).get("_embedded") or {}).get("objects") or []
    out = []
    for o in objs:
        item = (o.get("_embedded") or {}).get("indexableObject") or {}
        md = item.get("metadata") or {}
        handle = item.get("handle")
        title = _first(md, "dc.title")
        if not handle or not title:
            continue
        year = _first(md, "dc.date.issued")
        out.append(Candidate(
            handle=handle, url=HANDLE_URL + handle, title=re.sub(r"\s+", " ", title),
            year=year[:4] if year else None, authors=_all(md, "dc.contributor.author"),
            advisor=_first(md, "dc.contributor.advisor"), publisher=_first(md, "dc.publisher"),
            item_type=_first(md, "dc.type"), subjects=_all(md, "dc.subject"), crop=crop, zone=zone,
            queries=[query], abstract=re.sub(r"\s+", " ", _first(md, "dc.description.abstract") or ""),
        ))
    return out


def score(c: Candidate) -> float:
    """Rank: crop and zone named in the title count most, then topic words.
    A theses about another crop that mentions ours in passing ranks low."""
    title, text = c.title.lower(), (c.title + " " + c.abstract + " " + " ".join(c.subjects)).lower()
    s = 0.0
    if any(t.lower() in title for t in CROP_TERMS.get(c.crop, [c.crop])):
        s += 3.0
    elif any(t.lower() in text for t in CROP_TERMS.get(c.crop, [c.crop])):
        s += 1.0
    zone_terms = [t.lower() for t in ZONE_TERMS.get(c.zone, [c.zone])]
    if any(t in title for t in zone_terms):
        s += 2.0
    elif any(t in text for t in zone_terms):
        s += 1.0
    hits = [name for name, words in TOPICS.items() if any(w.lower() in text for w in words)]
    c.topics = hits
    s += 0.5 * len(hits)
    if c.item_type and "thesis" in c.item_type.lower():
        s += 0.25
    return round(s, 2)


def queries_for(crop: str, zone: str, topics: Iterable[str] = TOPICS) -> list[str]:
    name = CROP_TERMS.get(crop, [crop])[0]
    region = ZONE_TERMS.get(zone, [zone])[0]
    out = []
    for t in topics:
        words = TOPICS[t]
        out.append(f"{name} {words[0]} {region}")
    return out


def _http_get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def discover(crop: str, zone: str, per_query: int = 20,
             fetch: Callable[[str], dict] = _http_get, sleep: Callable[[float], None] = time.sleep) -> list[Candidate]:
    """Run every topic query for crop x zone; merge duplicates by handle; rank."""
    by_handle: dict[str, Candidate] = {}
    last = 0.0
    for q in queries_for(crop, zone):
        wait = MIN_INTERVAL_S - (time.monotonic() - last)
        if wait > 0:
            sleep(wait)
        last = time.monotonic()
        url = API + "?" + urllib.parse.urlencode({"query": q, "size": per_query, "page": 0})
        for c in parse_search(fetch(url), crop, zone, q):
            if c.handle in by_handle:
                by_handle[c.handle].queries.append(q)
            else:
                by_handle[c.handle] = c
    ranked = list(by_handle.values())
    for c in ranked:
        c.score = score(c)
    ranked.sort(key=lambda c: (-c.score, c.year or "", c.handle))
    return ranked


CSV_FIELDS = ["score", "handle", "url", "title", "year", "publisher", "item_type", "advisor",
              "authors", "topics", "queries", "review_status", "used_for"]


def write(cands: list[Candidate], crop: str, zone: str,
          candidate_dir: Path = CANDIDATE_DIR, cache_dir: Path = CACHE_DIR) -> tuple[Path, Path]:
    cdir, kdir = candidate_dir / zone, cache_dir / zone
    cdir.mkdir(parents=True, exist_ok=True)
    kdir.mkdir(parents=True, exist_ok=True)
    csv_path, cache_path = cdir / f"{crop}.csv", kdir / f"{crop}.jsonl"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        for c in cands:
            w.writerow({"score": c.score, "handle": c.handle, "url": c.url, "title": c.title, "year": c.year,
                        "publisher": c.publisher, "item_type": c.item_type, "advisor": c.advisor,
                        "authors": "; ".join(c.authors), "topics": "; ".join(c.topics),
                        "queries": " | ".join(c.queries), "review_status": "unread", "used_for": ""})
    with cache_path.open("w", encoding="utf-8") as f:
        for c in cands:
            f.write(json.dumps(asdict(c), ensure_ascii=False) + "\n")
    return csv_path, cache_path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--crop", choices=sorted(CROP_TERMS))
    ap.add_argument("--zone", default="saurashtra", choices=sorted(ZONE_TERMS))
    ap.add_argument("--all-saurashtra", action="store_true")
    ap.add_argument("--per-query", type=int, default=20)
    a = ap.parse_args()
    crops = SAURASHTRA_CROPS if a.all_saurashtra else [a.crop]
    zone = "saurashtra" if a.all_saurashtra else a.zone
    if not crops or crops == [None]:
        ap.error("--crop or --all-saurashtra")
    for crop in crops:
        cands = discover(crop, zone, a.per_query)
        p, _ = write(cands, crop, zone)
        top = sum(1 for c in cands if c.score >= 5)
        print(f"{crop:10s} {len(cands):4d} candidates, {top:3d} scoring >= 5 -> {p.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
