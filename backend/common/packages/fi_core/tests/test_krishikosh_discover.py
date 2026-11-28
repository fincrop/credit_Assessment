"""WP1.12: KrishiKosh discovery without the network (fake DSpace responses)."""
from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("kk", ROOT / "scripts" / "knowledge" / "krishikosh_discover.py")
kk = importlib.util.module_from_spec(spec)
sys.modules["kk"] = kk
spec.loader.exec_module(kk)


def _item(handle, title, abstract="", year="2021-09", typ="Thesis"):
    v = lambda s: [{"value": s}]  # noqa: E731
    md = {"dc.title": v(title), "dc.date.issued": v(year), "dc.type": v(typ),
          "dc.description.abstract": v(abstract), "dc.contributor.author": v("A. Student"),
          "dc.publisher": v("JAU, Junagadh")}
    return {"_embedded": {"indexableObject": {"handle": handle, "metadata": md}}}


def _payload(*items):
    return {"_embedded": {"searchResult": {"_embedded": {"objects": list(items)}}}}


def test_parse_and_score_rank_crop_and_zone_in_title_first():
    p = _payload(
        _item("1/1", "Effect of sowing date on cumin (Cuminum cyminum L.) under Saurashtra conditions",
              "Phenology and growing degree days were recorded."),
        _item("1/2", "Wheat irrigation scheduling in South Saurashtra", "cumin was a border crop"),
        _item("1/3", "Cumin wilt in North Gujarat"),
        {"_embedded": {"indexableObject": {"metadata": {}}}},          # no handle: dropped
    )
    cands = kk.parse_search(p, "Cumin", "saurashtra", "q")
    assert [c.handle for c in cands] == ["1/1", "1/2", "1/3"]
    scores = {c.handle: kk.score(c) for c in cands}
    assert scores["1/1"] > scores["1/3"] > 0 and scores["1/1"] > scores["1/2"]
    assert set(cands[0].topics) >= {"sowing", "phenology", "gdd"}


def test_discover_merges_duplicates_and_is_polite(tmp_path):
    calls, sleeps = [], []

    def fake_fetch(url):
        calls.append(url)
        return _payload(_item("1/9", "Cumin sowing date Saurashtra"), _item(f"1/{len(calls) + 10}", "Other"))

    cands = kk.discover("Cumin", "saurashtra", fetch=fake_fetch, sleep=sleeps.append)
    assert len(calls) == len(kk.TOPICS)
    assert all("krishikosh.egranth.ac.in" in u for u in calls)
    top = cands[0]
    assert top.handle == "1/9" and len(top.queries) == len(kk.TOPICS)
    assert len({c.handle for c in cands}) == len(cands)

    csv_path, cache_path = kk.write(cands, "Cumin", "saurashtra", tmp_path / "cand", tmp_path / "cache")
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert rows[0]["handle"] == "1/9" and rows[0]["review_status"] == "unread"
    assert "abstract" not in rows[0]                      # abstracts never go in the shipped CSV
    cached = [json.loads(line) for line in cache_path.open(encoding="utf-8")]
    assert "abstract" in cached[0]
