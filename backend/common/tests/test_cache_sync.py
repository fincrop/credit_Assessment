"""Satellite cache and monitoring outputs kept in the bucket, so a wiped server disk re-downloads nothing.

The bucket is a LocalBlobStore in a temp folder: the same contract as the
Supabase store (put/get/list), with no network.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

import cache_sync
from fi_platform.blobs import LocalBlobStore


@pytest.fixture
def env(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    bucket = LocalBlobStore(tmp_path / "bucket")
    monkeypatch.setenv("CROP_CACHE_ROOT", str(cache))
    monkeypatch.delenv("FI_CACHE_PREFIX", raising=False)
    cache_sync.reset()
    monkeypatch.setattr(cache_sync, "store", lambda: bucket)
    yield cache, bucket
    cache_sync.reset()


def test_remote_key_is_relative_to_the_cache_root(env):
    cache, _ = env
    assert cache_sync.remote_key(cache / "abc" / "s2_2026-08-14.npz") == "cache/abc/s2_2026-08-14.npz"
    assert cache_sync.remote_key(cache.parent / "elsewhere.npz") is None


def test_ensure_file_downloads_once_and_remembers_misses(env):
    cache, bucket = env
    bucket.put("cache/series/k.json", b'{"a": 1}')
    path = cache_sync.ensure_file(cache / "series" / "k.json")
    assert path.read_bytes() == b'{"a": 1}'
    calls = []
    real_get = bucket.get
    bucket.get = lambda key: calls.append(key) or real_get(key)
    cache_sync.ensure_file(cache / "series" / "missing.json")
    cache_sync.ensure_file(cache / "series" / "missing.json")
    assert calls == ["cache/series/missing.json"]                # second miss not retried
    assert not (cache / "series" / "missing.json").exists()


def test_a_wiped_server_restores_the_area_folder(env):
    cache, bucket = env
    area = cache / "0025f23bb586"
    area.mkdir(parents=True)
    (area / "s2_2026-08-14.npz").write_bytes(b"scene")
    (area / "s2_index.json").write_text("{}", encoding="utf-8")
    t0 = time.time()
    assert cache_sync.push_changed(t0 - 10) == 2

    for f in area.iterdir():                                     # the restart: disk wiped
        f.unlink()
    cache_sync.reset()
    cache_sync.store = lambda: bucket                            # same bucket, new process
    after_restart = time.time()
    cache_sync.ensure_dir(area)
    assert (area / "s2_2026-08-14.npz").read_bytes() == b"scene" and (area / "s2_index.json").exists()
    assert cache_sync.push_changed(after_restart) == 0          # restored files are not sent back
    (area / "s2_2026-10-01.npz").write_bytes(b"new scene")
    assert cache_sync.push_changed(after_restart) == 1


def test_push_changed_sends_only_new_files(env):
    cache, bucket = env
    old = cache / "a" / "old.npz"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old")
    import os

    past = time.time() - 3600
    os.utime(old, (past, past))
    started = time.time()
    (cache / "a" / "new.npz").write_bytes(b"new")
    (cache / "a" / "half.npz.part").write_bytes(b"partial")      # an interrupted write is never sent
    assert cache_sync.push_changed(started) == 1
    assert [r["key"] for r in bucket.list("cache")] == ["cache/a/new.npz"]


def test_push_all_seeds_the_bucket_and_skips_what_it_has(env):
    cache, bucket = env
    for name in ("x/1.npz", "x/2.npz", "y/weather.json"):
        p = cache / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(name.encode())
    assert cache_sync.push_all() == 3
    assert cache_sync.push_all() == 0


def test_job_outputs_round_trip(env, tmp_path, monkeypatch):
    _, bucket = env
    out = tmp_path / "outputs" / "job1"
    (out / "png").mkdir(parents=True)
    (out / "png" / "ndvi.png").write_bytes(b"png")
    (out / "products.json").write_text(json.dumps({"products": []}), encoding="utf-8")
    prefix = cache_sync.push_outputs(out, "job1")
    assert prefix == "outputs/monitoring/job1"

    from classification_monitoring import monitoring_runner as mr

    monkeypatch.setenv("MONITORING_RASTER_ROOT", str(tmp_path / "fresh_server"))
    result = {"raster_dir": "C:/somewhere/else/job1", "raster_store": prefix}
    folder = mr.resolve_raster_dir("job1", result)
    assert folder == tmp_path / "fresh_server" / "job1"
    assert (folder / "png" / "ndvi.png").read_bytes() == b"png"
    assert mr.resolve_raster_dir("job2", {"raster_dir": "/nope"}) is None


def test_sync_off_is_a_no_op(tmp_path, monkeypatch):
    for v in ("SUPABASE_URL", "SUPABASE_KEY", "STORAGE_BUCKET"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CROP_CACHE_ROOT", str(tmp_path))
    cache_sync.reset()
    assert cache_sync.enabled() is False and cache_sync.store() is None
    assert cache_sync.ensure_file(tmp_path / "a.npz") == tmp_path / "a.npz"
    assert cache_sync.push_changed(0) == 0 and cache_sync.push_outputs(tmp_path, "j") is None
    monkeypatch.setenv("SUPABASE_URL", "https://x.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "k")
    monkeypatch.setenv("STORAGE_BUCKET", "b")
    assert cache_sync.enabled() is True
    monkeypatch.setenv("FI_CACHE_SYNC", "off")
    assert cache_sync.enabled() is False
    cache_sync.reset()


def test_a_broken_bucket_never_breaks_a_run(env):
    cache, bucket = env

    def boom(*_a, **_k):
        raise RuntimeError("bucket down")

    bucket.get = bucket.list = bucket.put = boom
    assert cache_sync.ensure_file(cache / "a" / "s.npz") == cache / "a" / "s.npz"
    assert cache_sync.ensure_dir(cache / "a") == cache / "a"
    (cache / "a").mkdir(parents=True, exist_ok=True)
    (cache / "a" / "n.npz").write_bytes(b"n")
    assert cache_sync.push_changed(0) == 0


def test_the_raster_engine_restores_through_cache_dir(env, monkeypatch):
    cache, bucket = env
    from monitoring_package import ensure_importable

    ensure_importable()
    from src.raster import fetch

    seen = []
    monkeypatch.setattr(cache_sync, "ensure_dir", lambda p: seen.append(Path(p)) or p)

    class _Grid:
        def __init__(self):
            self.__dict__.update({"crs": "EPSG:32643", "transform": [10, 0, 0, 0, -10, 0], "shape": [4, 4]})

    monkeypatch.setattr(fetch, "_grid_key", lambda grid: "gridkey")
    folder = fetch.cache_dir(cache, _Grid())
    assert seen == [cache / "gridkey"] and folder == cache / "gridkey"
