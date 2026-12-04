"""Postgres backend (Supabase) for the storage interface. The only module in fi_platform that knows psycopg.

Each collection is one table ``(id text primary key, doc jsonb, updated_at)``: the
models' JSON form, row for row the same documents the Mongo backend stores, so a
collection can move between the two without touching callers. Geometry stays
GeoJSON inside ``doc``; a PostGIS column can be added later from ``doc->'geometry'``.

The filter subset of ``collection.py`` translates exactly:

  * equality             ``doc #> path = value::jsonb`` (``None`` matches missing or null)
  * ``$gt``/``$gte``/``$lt``/``$lte``   jsonb ordering (numbers numerically, ISO dates as text)
  * ``$ne``               ``IS DISTINCT FROM`` (missing fields match, as in Mongo)
  * ``$in``               ``= ANY(jsonb[])``
  * sort                 ascending puts nulls first, descending last (Mongo order)

``SCHEMA_SQL`` is the whole schema; ``ensure_schema`` runs it (idempotent), and
``backend/farm_monitoring/supabase/migrations/0001_farm_monitoring.sql`` is the
same text for the Supabase SQL editor.
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Any, Callable, Optional

from .collection import OPERATORS, DuplicateId, Sort, check_filter

TABLES = {
    "parcels": "parcels",
    "states": "parcel_state",
    "observations": "parcel_observations",
    "alerts": "alerts",
    "ground_truth": "ground_truth",
    "rasters": "parcel_rasters",
    "baselines": "village_baselines",
    "esg_projects": "esg_projects",
    "esg_evidence": "esg_evidence",
}

_INDEXES = {
    "parcels": [
        "CREATE UNIQUE INDEX IF NOT EXISTS parcels_tenant_external_ref ON parcels "
        "((doc->>'tenant'), (doc->>'external_ref')) WHERE jsonb_typeof(doc->'external_ref') = 'string'",
        "CREATE INDEX IF NOT EXISTS parcels_lgd_place ON parcels "
        "((doc#>>'{lgd,state}'), (doc#>>'{lgd,district}'), (doc#>>'{lgd,village}'))",
        "CREATE INDEX IF NOT EXISTS parcels_tenant_status ON parcels ((doc->>'tenant'), (doc->>'status'))",
    ],
    "parcel_state": [
        "CREATE INDEX IF NOT EXISTS parcel_state_season_asof ON parcel_state "
        "((doc->>'parcel_id'), (doc->>'season'), (doc->'year'), (doc->>'as_of'))",
    ],
    "parcel_observations": [
        "CREATE INDEX IF NOT EXISTS parcel_observations_kind ON parcel_observations "
        "((doc->>'parcel_id'), (doc->>'kind'))",
        "CREATE INDEX IF NOT EXISTS parcel_observations_review ON parcel_observations "
        "((doc->>'review_status'), (doc->>'reported_at'))",
    ],
    "alerts": [
        "CREATE INDEX IF NOT EXISTS alerts_parcel_expires ON alerts ((doc->>'parcel_id'), (doc->>'expires'))",
        "CREATE INDEX IF NOT EXISTS alerts_delivery ON alerts ((doc->>'delivered_at'), (doc->>'created_at'))",
    ],
    "ground_truth": [
        "CREATE INDEX IF NOT EXISTS ground_truth_season_year ON ground_truth ((doc->>'season'), (doc->'year'))",
    ],
    "village_baselines": [
        "CREATE INDEX IF NOT EXISTS village_baselines_season_asof ON village_baselines "
        "((doc->>'village_key'), (doc->>'season'), (doc->'year'), (doc->>'as_of'))",
    ],
    "esg_projects": [
        "CREATE INDEX IF NOT EXISTS esg_projects_tenant_org ON esg_projects ((doc->>'tenant'), (doc->>'org_id'))",
    ],
    "esg_evidence": [
        "CREATE INDEX IF NOT EXISTS esg_evidence_project ON esg_evidence "
        "((doc->>'project_id'), (doc->>'framework'), (doc->>'parcel_id'), (doc->>'check'))",
    ],
    "parcel_rasters": [
        "CREATE INDEX IF NOT EXISTS parcel_rasters_product_date ON parcel_rasters "
        "((doc->>'parcel_id'), (doc->>'product'), (doc->>'observed_on'))",
    ],
}


def _table_sql(table: str) -> str:
    return (f"CREATE TABLE IF NOT EXISTS {table} (\n"
            f"    id text PRIMARY KEY,\n"
            f"    doc jsonb NOT NULL,\n"
            f"    updated_at timestamptz NOT NULL DEFAULT now()\n"
            f")")


def schema_statements() -> list[str]:
    out = []
    for table in TABLES.values():
        out.append(_table_sql(table))
        # Supabase serves the public schema over its REST API: with row-level security on
        # and no policies, the anon / publishable key reads nothing. The backend connects
        # as the table owner over DATABASE_URL, which RLS does not restrict.
        out.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        out.extend(_INDEXES.get(table, []))
    return out


SCHEMA_SQL = ";\n\n".join(schema_statements()) + ";\n"


def _path(field: str) -> list[str]:
    return field.split(".")


def _j(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def compile_filter(filter_: dict) -> tuple[str, list]:
    """``(where_sql, params)`` for the supported filter subset (``TRUE`` when empty)."""
    check_filter(filter_)
    clauses: list[str] = []
    params: list = []
    for field, cond in filter_.items():
        expr = "(doc #> %s::text[])"
        is_ops = isinstance(cond, dict) and cond and all(k.startswith("$") for k in cond)
        if not is_ops:
            if cond is None:
                clauses.append(f"({expr} IS NULL OR {expr} = 'null'::jsonb)")
                params += [_path(field), _path(field)]
            else:
                clauses.append(f"{expr} = %s::jsonb")
                params += [_path(field), _j(cond)]
            continue
        for op, arg in cond.items():
            if op not in OPERATORS:                      # pragma: no cover - check_filter raised already
                raise ValueError(op)
            if op == "$ne":
                if arg is None:
                    clauses.append(f"({expr} IS NOT NULL AND {expr} <> 'null'::jsonb)")
                    params += [_path(field), _path(field)]
                else:
                    clauses.append(f"{expr} IS DISTINCT FROM %s::jsonb")
                    params += [_path(field), _j(arg)]
            elif op == "$in":
                values = [v for v in arg if v is not None]
                part = f"{expr} = ANY(%s::jsonb[])"
                params += [_path(field), [_j(v) for v in values]]
                if len(values) != len(list(arg)):
                    part = f"({part} OR {expr} IS NULL OR {expr} = 'null'::jsonb)"
                    params += [_path(field), _path(field)]
                clauses.append(part)
            else:
                sql_op = {"$gt": ">", "$gte": ">=", "$lt": "<", "$lte": "<="}[op]
                clauses.append(f"{expr} {sql_op} %s::jsonb")
                params += [_path(field), _j(arg)]
    return (" AND ".join(clauses) if clauses else "TRUE"), params


def compile_sort(sort: Sort) -> tuple[str, list]:
    if not sort:
        return "", []
    parts, params = [], []
    for field, direction in sort:
        parts.append("(doc #> %s::text[]) " + ("ASC NULLS FIRST" if direction > 0 else "DESC NULLS LAST"))
        params.append(_path(field))
    return " ORDER BY " + ", ".join(parts), params


def _unique_violation() -> tuple[type[BaseException], ...]:
    try:
        from psycopg import errors
    except ImportError:  # pragma: no cover - fake connections in tests
        return (DuplicateId,)
    return (errors.UniqueViolation,)


def _disconnects() -> tuple[type[BaseException], ...]:
    """Errors that mean the connection itself is gone (idle timeout, pooler restart, network)."""
    try:
        import psycopg
    except ImportError:  # pragma: no cover - fake connections in tests
        return (ConnectionError,)
    return (psycopg.OperationalError, psycopg.InterfaceError, ConnectionError)


log = logging.getLogger(__name__)


class ReconnectingConnection:
    """One shared connection that reopens itself when the server has closed it.

    Supabase (and its pooler) close idle connections; a long-running API process
    otherwise keeps a dead handle and every request fails with "the connection is
    closed". ``cursor()`` reopens a closed or broken connection first, and
    ``reconnect()`` drops the handle so the next ``cursor()`` opens a fresh one.
    """

    def __init__(self, open_: Callable[[], Any]) -> None:
        self._open = open_
        self._conn: Any = None
        self._lock = threading.Lock()

    def _live(self) -> Any:
        with self._lock:
            c = self._conn
            if c is None or getattr(c, "closed", False) or getattr(c, "broken", False):
                if c is not None:
                    log.info("Postgres connection was closed; reconnecting")
                self._conn = self._open()
            return self._conn

    def cursor(self) -> Any:
        return self._live().cursor()

    def reconnect(self) -> None:
        with self._lock:
            old, self._conn = self._conn, None
        try:
            if old is not None:
                old.close()
        except Exception:  # noqa: BLE001 - it is already dead
            pass

    def close(self) -> None:
        self.reconnect()


def _load(value: Any) -> dict:
    return json.loads(value) if isinstance(value, (str, bytes)) else value


class PostgresCollection:
    """One table. ``conn`` is a DB-API connection in autocommit mode (psycopg 3)."""

    def __init__(self, conn: Any, table: str) -> None:
        self._conn = conn
        self._table = table
        self._dup = _unique_violation()
        self._gone = _disconnects()

    def _exec(self, sql: str, params: list | tuple = ()) -> Any:
        try:
            cur = self._conn.cursor()
            cur.execute(sql, params)
            return cur
        except self._gone:
            # A dropped connection: reopen once and retry (statements are autocommit and
            # idempotent upserts / reads, so one retry is safe). Other errors pass through.
            reconnect = getattr(self._conn, "reconnect", None)
            if reconnect is None:
                raise
            reconnect()
            cur = self._conn.cursor()
            cur.execute(sql, params)
            return cur

    def get(self, id_: str) -> Optional[dict]:
        row = self._exec(f"SELECT doc FROM {self._table} WHERE id = %s", [id_]).fetchone()
        return _load(row[0]) if row else None

    def upsert(self, id_: str, doc: dict) -> None:
        try:
            self._exec(f"INSERT INTO {self._table} (id, doc) VALUES (%s, %s::jsonb) "
                       f"ON CONFLICT (id) DO UPDATE SET doc = EXCLUDED.doc, updated_at = now()",
                       [id_, _j(doc)])
        except self._dup as exc:                   # a unique secondary index, e.g. external_ref
            raise DuplicateId(str(exc)) from exc

    def insert(self, id_: str, doc: dict) -> None:
        try:
            self._exec(f"INSERT INTO {self._table} (id, doc) VALUES (%s, %s::jsonb)", [id_, _j(doc)])
        except self._dup as exc:
            raise DuplicateId(id_) from exc

    def set_fields(self, id_: str, fields: dict) -> bool:
        cur = self._exec(f"UPDATE {self._table} SET doc = doc || %s::jsonb, updated_at = now() WHERE id = %s",
                         [_j(fields), id_])
        return (cur.rowcount or 0) > 0

    def find(self, filter_: dict, sort: Sort = (), limit: int = 0) -> list[dict]:
        where, params = compile_filter(filter_)
        order, sparams = compile_sort(sort)
        sql = f"SELECT doc FROM {self._table} WHERE {where}{order}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [_load(r[0]) for r in self._exec(sql, params + sparams).fetchall()]


def ensure_schema(conn: Any) -> None:
    cur = conn.cursor()
    for stmt in schema_statements():
        cur.execute(stmt)


def connect(dsn: str) -> ReconnectingConnection:
    """A self-healing psycopg 3 connection in autocommit mode (Supabase: the pooled or direct DATABASE_URL)."""
    import psycopg

    conn = ReconnectingConnection(lambda: psycopg.connect(dsn, autocommit=True, prepare_threshold=None))
    conn.cursor()  # open now, so a bad DATABASE_URL fails at start-up, not on the first request
    return conn


def collection_factory(conn: Any) -> Callable[[str], PostgresCollection]:
    return lambda name: PostgresCollection(conn, TABLES[name])
