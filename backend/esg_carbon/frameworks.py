"""Framework checklists (EUDR, and the carbon methodologies as they are added), read from
the Knowledge Library data folder. Data, not code: a new framework is a YAML file plus
the checks it names."""
from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict, List, Optional

import yaml

RS_LEVELS = ("yes", "partly", "no")


def _data_dir():
    from fi_knowledge import DATA_DIR

    return DATA_DIR / "esg"


@lru_cache(maxsize=None)
def load(framework: str) -> Dict[str, Any]:
    path = _data_dir() / f"{framework}.yaml"
    if not path.is_file():
        raise KeyError(framework)
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    ids = [r["id"] for r in doc.get("requirements") or []]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{framework}: duplicate requirement ids")
    for r in doc.get("requirements") or []:
        if r.get("rs") not in RS_LEVELS:
            raise ValueError(f"{framework} {r.get('id')}: rs must be one of {RS_LEVELS}")
    return doc


def available() -> List[Dict[str, Any]]:
    """Every framework with a checklist file: id, name, version, status, cut-off and its checks."""
    out = []
    for path in sorted(_data_dir().glob("*.yaml")):
        doc = load(path.stem)
        out.append({
            "framework": doc.get("framework", path.stem), "name": doc.get("name"), "short": doc.get("short"),
            "version": doc.get("version"), "status": doc.get("status"), "cutoff_date": doc.get("cutoff_date"),
            "commodities": doc.get("commodities") or [], "note": doc.get("note"),
            "requirements": len(doc.get("requirements") or []),
            "checks": sorted({r["check"] for r in doc.get("requirements") or [] if r.get("check")}),
        })
    return out


def requirements(framework: str) -> List[Dict[str, Any]]:
    return list(load(framework).get("requirements") or [])


def requirement(framework: str, req_id: str) -> Optional[Dict[str, Any]]:
    return next((r for r in requirements(framework) if r["id"] == req_id), None)


def requirements_for_check(framework: str, check: str) -> List[str]:
    return [r["id"] for r in requirements(framework) if r.get("check") == check]
