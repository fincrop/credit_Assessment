"""The small document-collection contract the repositories are written against.

Backends implement only this. Filters are deliberately a tiny subset, so any
backend (Mongo now, PostGIS/SQL later) can translate them exactly:

  * ``{"a.b": value}``            equality on a (dotted) field; ``None`` matches missing
  * ``{"a": {"$gte": v}}``        also ``$gt``, ``$lte``, ``$lt``, ``$ne``, ``$in``

Values are JSON-mode: dates and datetimes are ISO strings, so they compare correctly as text.
"""
from __future__ import annotations

import copy
from typing import Any, Optional, Protocol, Sequence

Sort = Sequence[tuple[str, int]]

OPERATORS = ("$gte", "$gt", "$lte", "$lt", "$ne", "$in")


class DuplicateId(Exception):
    """A record with this id (or unique key) already exists."""


class Collection(Protocol):
    def get(self, id_: str) -> Optional[dict]: ...
    def upsert(self, id_: str, doc: dict) -> None: ...
    def insert(self, id_: str, doc: dict) -> None: ...          # raises DuplicateId
    def set_fields(self, id_: str, fields: dict) -> bool: ...
    def find(self, filter_: dict, sort: Sort = (), limit: int = 0,
             fields: Sequence[str] = ()) -> list[dict]: ...      # fields: dotted paths to return (all when empty)


def project(doc: dict, fields: Sequence[str]) -> dict:
    """Only the dotted ``fields`` of ``doc``, nested as in the document; missing paths are left out."""
    if not fields:
        return doc
    out: dict = {}
    for f in fields:
        v = _lookup(doc, f)
        if v is None:
            continue
        parts = f.split(".")
        cur = out
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = v
    return out


def _lookup(doc: dict, dotted: str) -> Any:
    cur: Any = doc
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _ok(value: Any, cond: Any) -> bool:
    if not (isinstance(cond, dict) and cond and all(k.startswith("$") for k in cond)):
        return value == cond
    for op, arg in cond.items():
        if op not in OPERATORS:
            raise ValueError(f"unsupported filter operator {op}")
        if op == "$ne":
            if value == arg:
                return False
            continue
        if op == "$in":
            if value not in arg:
                return False
            continue
        if value is None:
            return False
        if (op == "$gte" and not value >= arg) or (op == "$gt" and not value > arg) \
                or (op == "$lte" and not value <= arg) or (op == "$lt" and not value < arg):
            return False
    return True


def matches(doc: dict, filter_: dict) -> bool:
    return all(_ok(_lookup(doc, k), v) for k, v in filter_.items())


def check_filter(filter_: dict) -> None:
    for cond in filter_.values():
        if isinstance(cond, dict) and any(k.startswith("$") for k in cond):
            bad = [k for k in cond if k not in OPERATORS]
            if bad:
                raise ValueError(f"unsupported filter operator {bad[0]}")


def sort_docs(docs: list[dict], sort: Sort) -> list[dict]:
    for key, direction in reversed(list(sort)):
        present = [d for d in docs if _lookup(d, key) is not None]
        missing = [d for d in docs if _lookup(d, key) is None]
        present.sort(key=lambda d: _lookup(d, key), reverse=direction < 0)
        docs = (missing + present) if direction > 0 else (present + missing)   # Mongo: null sorts lowest
    return docs


class MemoryCollection:
    """In-process backend: tests, local runs without Mongo, and the reference semantics."""

    def __init__(self) -> None:
        self._docs: dict[str, dict] = {}

    def get(self, id_: str) -> Optional[dict]:
        doc = self._docs.get(id_)
        return copy.deepcopy(doc) if doc is not None else None

    def upsert(self, id_: str, doc: dict) -> None:
        self._docs[id_] = copy.deepcopy(doc)

    def insert(self, id_: str, doc: dict) -> None:
        if id_ in self._docs:
            raise DuplicateId(id_)
        self._docs[id_] = copy.deepcopy(doc)

    def set_fields(self, id_: str, fields: dict) -> bool:
        if id_ not in self._docs:
            return False
        self._docs[id_].update(copy.deepcopy(fields))
        return True

    def find(self, filter_: dict, sort: Sort = (), limit: int = 0, fields: Sequence[str] = ()) -> list[dict]:
        check_filter(filter_)
        docs = sort_docs([copy.deepcopy(d) for d in self._docs.values() if matches(d, filter_)], sort)
        docs = docs[:limit] if limit else docs
        return [project(d, fields) for d in docs] if fields else docs
