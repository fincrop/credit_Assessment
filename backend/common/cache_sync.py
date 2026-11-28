"""Keep the satellite / weather cache and the monitoring map outputs in the Supabase bucket.

A deployed server starts from a clean disk on every deploy, restart or wake-up,
so a cache that lives only on disk is lost and every run downloads its imagery
from Earth Engine again. With the bucket configured this module makes the disk a
working copy of the bucket:

  * before a cached file or area folder is used, anything the bucket has and the
    disk lacks is downloaded (``ensure_file``, ``ensure_dir``);
  * after a job, every cache file it wrote is uploaded (``push_changed``);
  * a monitoring job's map products are uploaded too (``push_outputs``) and put
    back on disk when an old job's map is requested (``restore_dir``).

Layout in the bucket (``STORAGE_BUCKET``)::

    cache/<path under the cache root>        e.g. cache/0025f23bb586/s2_2026-08-14.npz
    outputs/monitoring/<job_id>/...          png/, cog/, products.json

It is on when SUPABASE_URL, SUPABASE_KEY and STORAGE_BUCKET are set, unless
``FI_CACHE_SYNC=off``. Every failure is logged and swallowed: a bucket problem
means the engine downloads from Earth Engine as it would anyway, never a failed job.

Seed the bucket from a machine that already has a cache (run from backend/)::

    python -m common.cache_sync status
    python -m common.cache_sync push-all
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)

SYNC_ENV = "FI_CACHE_SYNC"
PREFIX_ENV = "FI_CACHE_PREFIX"
WORKERS_ENV = "FI_CACHE_SYNC_WORKERS"
OUTPUTS_PREFIX = "outputs/monitoring"

_lock = threading.Lock()
_store: Any = None
_store_ready = False
_pulled_dirs: set[str] = set()
_missing: set[str] = set()
_restored: set[str] = set()          # keys downloaded in this process: already in the bucket, never re-sent
_SKIP_SUFFIXES = (".tmp", ".part", ".lock")


# ------------------------------------------------------------------ configuration
def cache_root() -> Path:
    """The one cache root the raster engine and the classification replay store share."""
    env = os.environ.get("CROP_CACHE_ROOT") or os.environ.get("VILLAGE_REPLAY_ROOT")
    if env:
        return Path(env)
    from monitoring_package import monitoring_root

    return monitoring_root() / "cache"


def _prefix() -> str:
    return (os.environ.get(PREFIX_ENV) or "cache").strip("/") or "cache"


def enabled() -> bool:
    if (os.environ.get(SYNC_ENV) or "").strip().lower() in ("0", "off", "false", "no"):
        return False
    try:
        from fi_platform.blobs import supabase_configured
    except ImportError:
        return False
    return supabase_configured()


def store() -> Any:
    """The bucket, or None when sync is off. Built once per process."""
    global _store, _store_ready
    if not enabled():
        return None
    with _lock:
        if not _store_ready:
            try:
                from fi_platform.blobs import blob_store_from_env

                _store = blob_store_from_env()
            except Exception as exc:  # noqa: BLE001
                logger.warning("cache sync disabled: %s", exc)
                _store = None
            _store_ready = True
    return _store


def reset() -> None:
    """Forget the store and the per-process memo (tests, or after changing the environment)."""
    global _store, _store_ready
    with _lock:
        _store, _store_ready = None, False
        _pulled_dirs.clear()
        _missing.clear()
        _restored.clear()


def remote_key(path: Path) -> Optional[str]:
    """``cache/<relative path>`` for a file under the cache root; None outside it."""
    try:
        rel = Path(path).resolve().relative_to(cache_root().resolve())
    except ValueError:
        return None
    rel_posix = rel.as_posix()
    return f"{_prefix()}/{rel_posix}" if rel_posix not in ("", ".") else _prefix()


def _workers() -> int:
    try:
        return max(1, int(os.environ.get(WORKERS_ENV) or 8))
    except ValueError:
        return 8


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _download(blobs: Any, key: str, path: Path) -> bool:
    try:
        _write_atomic(path, blobs.get(key))
        _restored.add(key)
        return True
    except Exception as exc:  # noqa: BLE001 - a miss or a network error: Earth Engine fills it
        logger.debug("cache sync: %s not downloaded (%s)", key, exc)
        return False


def _upload(blobs: Any, key: str, path: Path) -> bool:
    try:
        blobs.put(key, path.read_bytes(), "application/octet-stream")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache sync: upload of %s failed: %s", key, exc)
        return False


def _parallel(fn, jobs: Iterable[tuple]) -> int:
    jobs = list(jobs)
    if not jobs:
        return 0
    with ThreadPoolExecutor(max_workers=min(_workers(), len(jobs))) as pool:
        return sum(1 for ok in pool.map(lambda j: fn(*j), jobs) if ok)


# ------------------------------------------------------------------ pull (before use)
def ensure_file(path: Path) -> Path:
    """Download one cached file from the bucket if the disk lacks it. Always returns ``path``."""
    path = Path(path)
    if path.exists():
        return path
    blobs = store()
    key = remote_key(path) if blobs is not None else None
    if key is None or key in _missing:
        return path
    if not _download(blobs, key, path):
        _missing.add(key)
    return path


def ensure_dir(path: Path) -> Path:
    """Download every file of a cached folder (an area's scenes, index and weather) the disk lacks.

    Once per folder per process: later calls in the same process see the local copy.
    """
    path = Path(path)
    blobs = store()
    key = remote_key(path) if blobs is not None else None
    if key is None:
        return path
    with _lock:
        if key in _pulled_dirs:
            return path
        _pulled_dirs.add(key)
    try:
        listing = blobs.list(key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache sync: could not list %s: %s", key, exc)
        return path
    jobs = []
    for row in listing:
        rel = row["key"][len(key):].lstrip("/")
        local = path / rel
        if rel and not local.exists():
            jobs.append((blobs, row["key"], local))
    got = _parallel(_download, jobs)
    if got:
        logger.info("cache sync: restored %d file(s) of %s from the bucket", got, key)
    return path


# ------------------------------------------------------------------ push (after a job)
def _local_files(root: Path, since: Optional[float] = None) -> list[Path]:
    if not root.is_dir():
        return []
    out = []
    for p in root.rglob("*"):
        if not p.is_file() or p.name.startswith(".") or p.name.endswith(_SKIP_SUFFIXES):
            continue
        if since is not None and p.stat().st_mtime < since:
            continue
        out.append(p)
    return out


def push_changed(since: float) -> int:
    """Upload every cache file written since ``since`` (a ``time.time()`` stamp). Returns the count."""
    blobs = store()
    if blobs is None:
        return 0
    try:
        root = cache_root()
        jobs = [(blobs, remote_key(p), p) for p in _local_files(root, since - 2.0)]
        sent = _parallel(_upload, [j for j in jobs if j[1] and j[1] not in _restored])
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache sync: push failed: %s", exc)
        return 0
    if sent:
        logger.info("cache sync: uploaded %d cache file(s)", sent)
    return sent


def push_all(skip_existing: bool = True) -> int:
    """Upload the whole local cache (seeding the bucket). Skips files the bucket already has."""
    blobs = store()
    if blobs is None:
        raise RuntimeError("cache sync is off: set SUPABASE_URL, SUPABASE_KEY and STORAGE_BUCKET")
    root = cache_root()
    files = _local_files(root)
    have: set[str] = set()
    if skip_existing:
        try:
            have = {r["key"] for r in blobs.list(_prefix())}
        except Exception as exc:  # noqa: BLE001
            logger.warning("cache sync: listing failed, uploading everything: %s", exc)
    jobs = [(blobs, k, p) for p in files if (k := remote_key(p)) and k not in have]
    return _parallel(_upload, jobs)


# ------------------------------------------------------------------ monitoring outputs
def outputs_prefix(job_id: str) -> str:
    return f"{OUTPUTS_PREFIX}/{job_id}"


def push_outputs(local_dir: Path, job_id: str) -> Optional[str]:
    """Upload a finished job's map products; returns the bucket prefix, or None when sync is off."""
    blobs = store()
    local_dir = Path(local_dir)
    if blobs is None or not local_dir.is_dir():
        return None
    prefix = outputs_prefix(job_id)
    jobs = [(blobs, f"{prefix}/{p.relative_to(local_dir).as_posix()}", p) for p in _local_files(local_dir)]
    sent = _parallel(_upload, jobs)
    if sent != len(jobs):
        logger.warning("cache sync: %d of %d output file(s) of job %s uploaded", sent, len(jobs), job_id)
    return prefix if sent else None


def restore_dir(prefix: str, local_dir: Path) -> bool:
    """Put a job's map products back on disk from the bucket. True when anything was restored."""
    blobs = store()
    if blobs is None or not prefix:
        return False
    try:
        listing = blobs.list(prefix)
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache sync: could not list %s: %s", prefix, exc)
        return False
    local_dir = Path(local_dir)
    jobs = [(blobs, r["key"], local_dir / r["key"][len(prefix):].lstrip("/"))
            for r in listing if not (local_dir / r["key"][len(prefix):].lstrip("/")).exists()]
    return _parallel(_download, jobs) > 0 or bool(listing)


# ------------------------------------------------------------------ CLI
def _main(argv: list[str]) -> int:  # pragma: no cover - needs a bucket
    import sitepaths  # noqa: F401

    sitepaths.load_env()
    reset()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cmd = argv[0] if argv else "status"
    root = cache_root()
    if cmd == "status":
        files = _local_files(root)
        size = sum(p.stat().st_size for p in files)
        print(f"cache root : {root}")
        print(f"local files: {len(files)} ({size / 1e6:.1f} MB)")
        print(f"bucket sync: {'on' if enabled() else 'off (set SUPABASE_URL, SUPABASE_KEY, STORAGE_BUCKET)'}")
        if store() is not None:
            remote = store().list(_prefix())
            print(f"bucket     : {len(remote)} file(s) under {_prefix()}/")
        return 0
    if cmd == "push-all":
        t0 = time.time()
        n = push_all()
        print(f"uploaded {n} file(s) in {time.time() - t0:.0f}s")
        return 0
    print("usage: python -m common.cache_sync [status|push-all]")
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_main(sys.argv[1:]))
