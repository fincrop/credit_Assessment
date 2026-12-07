"""Supabase backends: Postgres records (SQL translation, adapter) and the Storage bucket (REST).

No database or network here: the adapter runs against a recording connection and
the bucket against a fake HTTP session. The shared repository suite in
test_storage.py runs on a real Postgres when FI_TEST_DATABASE_URL is set.
"""
from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest

from fi_platform.blobs import BlobStoreError, LocalBlobStore, SupabaseBlobStore, blob_store_from_env
from fi_platform.storage import ParcelRaster, memory_storage, postgres_storage
from fi_platform.storage.collection import DuplicateId
from fi_platform.storage.postgres import (SCHEMA_SQL, TABLES, PostgresCollection, compile_filter, compile_sort,
                                          schema_statements)


# ------------------------------------------------------------------ SQL translation
def test_equality_and_missing():
    where, params = compile_filter({"tenant": "t1", "lgd.village": None})
    assert where == ("(doc #> %s::text[]) = %s::jsonb AND "
                     "((doc #> %s::text[]) IS NULL OR (doc #> %s::text[]) = 'null'::jsonb)")
    assert params == [["tenant"], '"t1"', ["lgd", "village"], ["lgd", "village"]]


def test_range_ne_and_in():
    where, params = compile_filter({"as_of": {"$gte": "2026-06-01", "$lt": "2026-07-01"},
                                    "status": {"$ne": "retired"}, "kind": {"$in": ["photo", "yield"]}})
    assert "(doc #> %s::text[]) >= %s::jsonb" in where and "(doc #> %s::text[]) < %s::jsonb" in where
    assert "IS DISTINCT FROM %s::jsonb" in where and "= ANY(%s::jsonb[])" in where
    assert params[:4] == [["as_of"], '"2026-06-01"', ["as_of"], '"2026-07-01"']
    assert params[-1] == ['"photo"', '"yield"']


def test_in_with_none_also_matches_missing():
    where, params = compile_filter({"delivered_at": {"$in": [None, "x"]}})
    assert "IS NULL" in where and params[1] == ['"x"']


def test_empty_filter_and_unsupported_operator():
    assert compile_filter({}) == ("TRUE", [])
    with pytest.raises(ValueError):
        compile_filter({"x": {"$regex": "a"}})


def test_sort_matches_mongo_null_order():
    order, params = compile_sort([("as_of", -1), ("created_at", 1)])
    assert order == (" ORDER BY (doc #> %s::text[]) DESC NULLS LAST, "
                     "(doc #> %s::text[]) ASC NULLS FIRST")
    assert params == [["as_of"], ["created_at"]]
    assert compile_sort(()) == ("", [])


def test_schema_covers_every_collection_and_is_idempotent():
    stmts = schema_statements()
    for table in TABLES.values():
        assert any(s.startswith(f"CREATE TABLE IF NOT EXISTS {table} ") for s in stmts), table
    assert all("IF NOT EXISTS" in s or "ENABLE ROW LEVEL SECURITY" in s for s in stmts)
    for table in TABLES.values():                     # Supabase REST cannot read Farm Monitoring tables
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in stmts
    assert "parcels_tenant_external_ref" in SCHEMA_SQL and "UNIQUE" in SCHEMA_SQL


# ------------------------------------------------------------------ adapter over a recording connection
class _Cursor:
    def __init__(self, conn):
        self.conn, self.rowcount, self._rows = conn, 0, []

    def execute(self, sql, params=()):
        self.conn.log.append((sql, list(params)))
        if self.conn.raise_next:
            exc, self.conn.raise_next = self.conn.raise_next, None
            raise exc
        self._rows = self.conn.rows
        self.rowcount = self.conn.rowcount

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _Conn:
    def __init__(self):
        self.log, self.rows, self.rowcount, self.raise_next = [], [], 0, None

    def cursor(self):
        return _Cursor(self)


def test_adapter_sql_round_trip():
    conn = _Conn()
    col = PostgresCollection(conn, "parcels")
    col.upsert("pcl_1", {"tenant": "t", "n": 1})
    sql, params = conn.log[-1]
    assert sql.startswith("INSERT INTO parcels (id, doc) VALUES (%s, %s::jsonb) ON CONFLICT (id) DO UPDATE")
    assert params[0] == "pcl_1" and json.loads(params[1]) == {"n": 1, "tenant": "t"}

    conn.rows = [('{"tenant": "t", "n": 1}',)]
    assert col.get("pcl_1") == {"tenant": "t", "n": 1}
    conn.rows = [({"a": 1},), ({"a": 2},)]                    # psycopg returns jsonb already decoded
    assert col.find({"tenant": "t"}, sort=[("a", 1)], limit=5) == [{"a": 1}, {"a": 2}]
    assert conn.log[-1][0].endswith("ORDER BY (doc #> %s::text[]) ASC NULLS FIRST LIMIT 5")

    conn.rowcount = 1
    assert col.set_fields("pcl_1", {"status": "retired"}) is True
    assert conn.log[-1][0].startswith("UPDATE parcels SET doc = doc || %s::jsonb")
    conn.rowcount = 0
    assert col.set_fields("missing", {"status": "retired"}) is False


def test_unique_violation_becomes_duplicate_id():
    conn = _Conn()
    col = PostgresCollection(conn, "parcels")
    conn.raise_next = col._dup[0]("duplicate key value violates unique constraint")
    with pytest.raises(DuplicateId):
        col.insert("pcl_1", {})


def test_postgres_storage_creates_the_schema():
    conn = _Conn()
    store = postgres_storage(conn)
    assert store.backend == "supabase"
    assert [sql for sql, _ in conn.log] == schema_statements()


# ------------------------------------------------------------------ blob stores
def test_local_blob_store_round_trip(tmp_path):
    blobs = LocalBlobStore(tmp_path)
    key = blobs.put("t/pcl_1/2026/kharif/2026-08-14/ndvi.tif", b"II*\x00", "image/tiff")
    assert blobs.exists(key) and blobs.get(key) == b"II*\x00" and blobs.url(key) is None
    blobs.delete(key)
    assert not blobs.exists(key)
    for bad in ("../escape.tif", "a//b.tif", ""):
        with pytest.raises(ValueError):
            blobs.put(bad, b"")


class _Session:
    def __init__(self, status=200, payload=None):
        self.calls, self.status, self.payload = [], status, payload or {}

    def _resp(self):
        return SimpleNamespace(status_code=self.status, text="nope", content=b"tif",
                               json=lambda: self.payload)

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        return self._resp()

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return self._resp()

    def head(self, url, **kw):
        self.calls.append(("HEAD", url, kw))
        return self._resp()

    def delete(self, url, **kw):
        self.calls.append(("DELETE", url, kw))
        return self._resp()


def test_supabase_upload_and_signed_url():
    s = _Session(payload={"signedURL": "/object/sign/farm-monitoring/t/pcl_1/ndvi.tif?token=abc"})
    blobs = SupabaseBlobStore("https://proj.supabase.co/", "service-key", "farm-monitoring", session=s)
    blobs.put("t/pcl_1/ndvi.tif", b"tif", "image/tiff")
    method, url, kw = s.calls[-1]
    assert (method, url) == ("POST", "https://proj.supabase.co/storage/v1/object/farm-monitoring/t/pcl_1/ndvi.tif")
    assert kw["headers"]["x-upsert"] == "true" and kw["headers"]["Content-Type"] == "image/tiff"
    assert kw["headers"]["apikey"] == "service-key" and kw["data"] == b"tif"
    assert blobs.url("t/pcl_1/ndvi.tif", expires_in=600) == (
        "https://proj.supabase.co/storage/v1/object/sign/farm-monitoring/t/pcl_1/ndvi.tif?token=abc")
    assert s.calls[-1][2]["json"] == {"expiresIn": 600}
    assert blobs.get("t/pcl_1/ndvi.tif") == b"tif"


def test_supabase_errors_are_raised_without_the_key():
    blobs = SupabaseBlobStore("https://proj.supabase.co", "service-key", "b", session=_Session(status=403))
    with pytest.raises(BlobStoreError) as err:
        blobs.put("k.tif", b"")
    assert "service-key" not in str(err.value) and "403" in str(err.value)
    with pytest.raises(ValueError):
        SupabaseBlobStore("", "k", "b", session=_Session())


def test_blob_store_from_env(monkeypatch, tmp_path):
    for v in ("SUPABASE_URL", "SUPABASE_KEY", "STORAGE_BUCKET", "FI_ARCHIVE_DIR"):
        monkeypatch.delenv(v, raising=False)
    assert blob_store_from_env(default_dir=tmp_path).backend == "local"
    with pytest.raises(RuntimeError):
        blob_store_from_env()
    monkeypatch.setenv("SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "k")
    monkeypatch.setenv("STORAGE_BUCKET", "farm-monitoring")
    store = blob_store_from_env(default_dir=tmp_path)
    assert store.backend == "supabase" and store.bucket == "farm-monitoring"


# ------------------------------------------------------------------ raster index
def test_raster_index_is_idempotent_and_ordered():
    store = memory_storage()
    def r(day, product="ndvi", **kw):
        return ParcelRaster(parcel_id="pcl_1", product=product, observed_on=day, season="kharif", year=2026,
                            blob_key=f"t/pcl_1/{day}/{product}.tif", **kw)
    a = store.rasters.put(r(date(2026, 8, 14)))
    store.rasters.put(r(date(2026, 7, 30)))
    store.rasters.put(r(date(2026, 8, 14), "stress_class"))
    again = store.rasters.put(r(date(2026, 8, 14), size_bytes=10))     # same parcel/product/date: replaced
    assert again.raster_id == a.raster_id
    assert [x.observed_on.isoformat() for x in store.rasters.for_parcel("pcl_1", "ndvi")] == ["2026-07-30",
                                                                                             "2026-08-14"]
    assert store.rasters.latest("pcl_1", "ndvi").size_bytes == 10
    assert len(store.rasters.for_parcel("pcl_1", since=date(2026, 8, 1))) == 2


def test_supabase_list_walks_folders():
    class _ListSession(_Session):
        def post(self, url, **kw):
            self.calls.append(("POST", url, kw))
            prefix = kw["json"]["prefix"]
            rows = {"cache/": [{"name": "abc", "id": None}, {"name": "top.json", "id": "1", "metadata": {"size": 3}}],
                    "cache/abc/": [{"name": "s2_2026-08-14.npz", "id": "2", "metadata": {"size": 10}},
                                   {"name": ".emptyFolderPlaceholder", "id": "3", "metadata": {}}]}[prefix]
            return SimpleNamespace(status_code=200, text="", json=lambda: rows)

    s = _ListSession()
    blobs = SupabaseBlobStore("https://proj.supabase.co", "k", "farm-monitoring", session=s)
    assert blobs.list("cache") == [{"key": "cache/abc/s2_2026-08-14.npz", "size": 10},
                                   {"key": "cache/top.json", "size": 3}]
    assert s.calls[0][1] == "https://proj.supabase.co/storage/v1/object/list/farm-monitoring"


def test_local_list_is_recursive(tmp_path):
    blobs = LocalBlobStore(tmp_path)
    blobs.put("cache/a/1.npz", b"1")
    blobs.put("cache/a/b/2.npz", b"22")
    assert blobs.list("cache") == [{"key": "cache/a/1.npz", "size": 1}, {"key": "cache/a/b/2.npz", "size": 2}]
    assert blobs.list("nothing") == []


# ------------------------------------------------------------------ dropped connections
def test_closed_connection_is_reopened_before_use():
    from fi_platform.storage.postgres import ReconnectingConnection

    opened = []

    def open_():
        c = _Conn()
        c.closed = False
        opened.append(c)
        return c

    conn = ReconnectingConnection(open_)
    col = PostgresCollection(conn, "parcels")
    col.get("a")
    opened[0].closed = True                  # Supabase closed the idle connection
    conn.rows = []
    col.get("b")
    assert len(opened) == 2 and opened[1].log[-1][1] == ["b"]


def test_statement_on_a_dropped_connection_is_retried_once():
    import psycopg
    from fi_platform.storage.postgres import ReconnectingConnection

    opened = []

    def open_():
        c = _Conn()
        if not opened:
            c.raise_next = psycopg.OperationalError("the connection is closed")
        opened.append(c)
        return c

    col = PostgresCollection(ReconnectingConnection(open_), "parcels")
    assert col.find({"tenant": "t"}) == []
    assert len(opened) == 2 and len(opened[1].log) == 1


def test_other_errors_are_not_retried():
    import psycopg
    from fi_platform.storage.postgres import ReconnectingConnection

    opened = []

    def open_():
        c = _Conn()
        c.raise_next = psycopg.errors.SyntaxError("bad sql")
        opened.append(c)
        return c

    col = PostgresCollection(ReconnectingConnection(open_), "parcels")
    with pytest.raises(psycopg.errors.SyntaxError):
        col.get("a")
    assert len(opened) == 1


def test_storage_retries_timeouts_then_gives_up(monkeypatch):
    import time as _time

    monkeypatch.setattr(_time, "sleep", lambda s: None)

    class ReadTimeout(Exception):
        pass

    class Flaky:
        def __init__(self, failures):
            self.failures, self.calls = failures, 0

        def post(self, url, **kw):
            self.calls += 1
            if self.calls <= self.failures:
                raise ReadTimeout("The read operation timed out")
            return type("R", (), {"status_code": 200, "text": "", "json": lambda self: {}})()

    ok = Flaky(failures=2)
    store = SupabaseBlobStore("https://proj.supabase.co", "service-key", "b", session=ok)
    assert store.put("a/b.tif", b"x") == "a/b.tif" and ok.calls == 3

    down = Flaky(failures=99)
    store = SupabaseBlobStore("https://proj.supabase.co", "service-key", "b", session=down)
    with pytest.raises(ReadTimeout):
        store.put("a/b.tif", b"x")
    assert down.calls == SupabaseBlobStore.RETRIES


def test_pool_runs_statements_side_by_side():
    import threading
    import time

    from fi_platform.storage.postgres import ReconnectingConnection

    class SlowConn:
        closed = broken = False

        def cursor(self):
            return self

        def execute(self, sql, params=()):
            time.sleep(0.3)

        def close(self):
            self.closed = True

    opened = []
    pool = ReconnectingConnection(lambda: opened.append(SlowConn()) or opened[-1], size=3)
    t0 = time.time()
    threads = [threading.Thread(target=pool.run, args=("SELECT 1",)) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert time.time() - t0 < 0.8 and len(opened) == 3          # not 3 x 0.3 s in a queue
    pool.run("SELECT 1")
    assert len(opened) == 3                                     # idle connections are reused


def test_keepalive_replaces_a_dead_idle_connection():
    import time

    from fi_platform.storage.postgres import ReconnectingConnection

    class Conn:
        def __init__(self):
            self.closed = self.broken = False
            self.fail = False

        def cursor(self):
            return self

        def execute(self, sql, params=()):
            if self.fail:
                raise ConnectionError("dropped")

        def close(self):
            self.closed = True

    opened = []
    pool = ReconnectingConnection(lambda: opened.append(Conn()) or opened[-1], size=2)
    pool.run("SELECT 1")
    opened[0].fail = True                                       # the pooler dropped it while idle
    pool.start_keepalive(0.05)
    time.sleep(0.3)
    assert opened[0].closed and not pool._idle                  # dropped in the background
    pool.run("SELECT 1")
    assert len(opened) == 2                                     # the request got a fresh one at once
