"""Blob storage for rasters and other files (Farm Monitoring GeoTIFF archive).

    from fi_platform.blobs import blob_store_from_env
    blobs = blob_store_from_env()
    blobs.put("default/pcl_x/2026/kharif/2026-08-14/ndvi.tif", data, "image/tiff")

Two backends behind one small contract:

  * ``SupabaseBlobStore`` -- a Supabase Storage bucket over its REST API
    (``SUPABASE_URL``, ``SUPABASE_KEY``, ``STORAGE_BUCKET``). Use the service-role
    key on the server only; never ship it to the browser.
  * ``LocalBlobStore`` -- a folder, for local runs and tests.

Keys are POSIX-style relative paths. Nothing here knows about parcels.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional, Protocol
from urllib.parse import quote

SUPABASE_URL_ENV = "SUPABASE_URL"
SUPABASE_KEY_ENV = "SUPABASE_KEY"
BUCKET_ENV = "STORAGE_BUCKET"
LOCAL_DIR_ENV = "FI_ARCHIVE_DIR"


class BlobStore(Protocol):
    backend: str

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def url(self, key: str, expires_in: int = 3600) -> Optional[str]: ...
    def delete(self, key: str) -> None: ...
    def list(self, prefix: str) -> list[dict]: ...      # [{"key": ..., "size": ...}], recursive


def _clean_key(key: str) -> str:
    key = key.replace("\\", "/").strip("/")
    if not key or any(part in ("", ".", "..") for part in key.split("/")):
        raise ValueError(f"invalid blob key {key!r}")
    return key


class LocalBlobStore:
    backend = "local"

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root / _clean_key(key)

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return _clean_key(key)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def url(self, key: str, expires_in: int = 3600) -> Optional[str]:
        return None          # served through the API, not a public URL

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def list(self, prefix: str) -> list[dict]:
        base = self.root / _clean_key(prefix)
        if not base.is_dir():
            return []
        return [{"key": p.relative_to(self.root).as_posix(), "size": p.stat().st_size}
                for p in sorted(base.rglob("*")) if p.is_file()]


class BlobStoreError(RuntimeError):
    pass


class SupabaseBlobStore:
    """Supabase Storage REST (``/storage/v1``). ``session`` is a ``requests.Session``-like object."""

    backend = "supabase"

    def __init__(self, url: str, key: str, bucket: str, session: Any = None, timeout: float = 60.0) -> None:
        if not (url and key and bucket):
            raise ValueError("SUPABASE_URL, SUPABASE_KEY and STORAGE_BUCKET are all required")
        self.base = url.rstrip("/") + "/storage/v1"
        self.bucket = bucket
        self._headers = {"Authorization": f"Bearer {key}", "apikey": key}
        self._timeout = timeout
        if session is None:
            import requests

            session = requests.Session()
        self._s = session

    def _object(self, key: str) -> str:
        return f"{self.base}/object/{quote(self.bucket)}/{quote(_clean_key(key))}"

    RETRIES = 4                          # attempts per request
    RETRY_STATUS = (429, 500, 502, 503, 504)

    def _send(self, method: str, url: str, **kw: Any) -> Any:
        """One storage request, retried with backoff (1, 2, 4 s) on timeouts, dropped
        connections, 429 and 5xx. Every write is an upsert, so a retry is safe."""
        import time

        kw.setdefault("timeout", self._timeout)
        last: Optional[BaseException] = None
        for attempt in range(self.RETRIES):
            try:
                resp = getattr(self._s, method)(url, **kw)
                if getattr(resp, "status_code", 200) not in self.RETRY_STATUS or attempt == self.RETRIES - 1:
                    return resp
            except Exception as exc:  # noqa: BLE001 - requests' Timeout / ConnectionError and friends
                if not _transient(exc) or attempt == self.RETRIES - 1:
                    raise
                last = exc
            time.sleep(2 ** attempt)
        raise BlobStoreError(f"Supabase Storage unreachable: {last}")

    def _check(self, resp: Any, what: str) -> Any:
        if resp.status_code >= 400:
            raise BlobStoreError(f"Supabase Storage {what} failed: HTTP {resp.status_code} {resp.text[:200]}")
        return resp

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        headers = {**self._headers, "Content-Type": content_type, "x-upsert": "true"}
        self._check(self._send('post', self._object(key), data=data, headers=headers, timeout=self._timeout), "upload")
        return _clean_key(key)

    def get(self, key: str) -> bytes:
        resp = self._check(self._send('get', self._object(key), headers=self._headers, timeout=self._timeout),
                           "download")
        return resp.content

    def exists(self, key: str) -> bool:
        resp = self._send('head', self._object(key), headers=self._headers, timeout=self._timeout)
        return resp.status_code == 200

    def url(self, key: str, expires_in: int = 3600) -> Optional[str]:
        """A time-limited signed download URL (the bucket stays private)."""
        sign = f"{self.base}/object/sign/{quote(self.bucket)}/{quote(_clean_key(key))}"
        resp = self._check(self._send('post', sign, json={"expiresIn": int(expires_in)}, headers=self._headers,
                                        timeout=self._timeout), "sign")
        signed = (resp.json() or {}).get("signedURL") or (resp.json() or {}).get("signedUrl")
        if not signed:
            return None
        return signed if signed.startswith("http") else self.base + (signed if signed.startswith("/") else "/" + signed)

    def list(self, prefix: str) -> list[dict]:
        """Every object under ``prefix`` (recursive). Supabase lists one folder level per call."""
        out: list[dict] = []
        pending = [_clean_key(prefix)]
        url = f"{self.base}/object/list/{quote(self.bucket)}"
        while pending:
            folder = pending.pop()
            offset = 0
            while True:
                resp = self._check(self._send('post', url, json={"prefix": folder + "/", "limit": 1000, "offset": offset,
                                                           "sortBy": {"column": "name", "order": "asc"}},
                                                headers=self._headers, timeout=self._timeout), "list")
                rows = resp.json() or []
                for row in rows:
                    name = row.get("name")
                    if not name or name == ".emptyFolderPlaceholder":
                        continue
                    if row.get("id") is None:                       # a sub-folder
                        pending.append(f"{folder}/{name}")
                    else:
                        size = (row.get("metadata") or {}).get("size")
                        out.append({"key": f"{folder}/{name}", "size": int(size) if size is not None else None})
                if len(rows) < 1000:
                    break
                offset += 1000
        return sorted(out, key=lambda r: r["key"])

    def delete(self, key: str) -> None:
        self._check(self._send('delete', f"{self.base}/object/{quote(self.bucket)}", json={"prefixes": [_clean_key(key)]},
                                   headers=self._headers, timeout=self._timeout), "delete")


def supabase_configured() -> bool:
    return all((os.environ.get(v) or "").strip() for v in (SUPABASE_URL_ENV, SUPABASE_KEY_ENV, BUCKET_ENV))


def blob_store_from_env(default_dir: Optional[str | Path] = None) -> BlobStore:
    """The Supabase bucket when SUPABASE_URL / SUPABASE_KEY / STORAGE_BUCKET are set, else a local folder."""
    if supabase_configured():
        return SupabaseBlobStore(os.environ[SUPABASE_URL_ENV].strip(), os.environ[SUPABASE_KEY_ENV].strip(),
                                 os.environ[BUCKET_ENV].strip())
    root = (os.environ.get(LOCAL_DIR_ENV) or "").strip() or default_dir
    if not root:
        raise RuntimeError("No blob store: set SUPABASE_URL, SUPABASE_KEY and STORAGE_BUCKET, or FI_ARCHIVE_DIR")
    return LocalBlobStore(root)


def _transient(exc: BaseException) -> bool:
    """A network failure worth retrying (timeouts, resets), not a programming error."""
    name = type(exc).__name__
    return any(k in name for k in ("Timeout", "ConnectionError", "ChunkedEncodingError", "ProtocolError"))         or isinstance(exc, (TimeoutError, ConnectionError))
