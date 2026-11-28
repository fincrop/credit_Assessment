"""Shared runtime for the API gateway and the component routers.

One Mongo client for the job collections, the service-key check, CORS origins.
Each component router reads its collections through ``collection(name)`` so a
router never opens its own client.
"""
from __future__ import annotations

import logging
import os
from typing import Any, List, Optional

from fastapi import Header, HTTPException

logger = logging.getLogger(__name__)

_mongo: Any = None


def db_name() -> str:
    return os.environ.get("MONGODB_DATABASE") or os.environ.get("MONGODB_DB") or "agristack"


def open_mongo() -> Any:
    """Connect once at startup; None when MONGODB_URI is unset or Mongo is down."""
    global _mongo
    uri = os.environ.get("MONGODB_URI", "").strip()
    if not uri:
        _mongo = None
        return None
    try:
        from pymongo import MongoClient

        client = MongoClient(uri, serverSelectionTimeoutMS=8000)
        client.admin.command("ping")
        _mongo = client
        logger.info("Mongo ready (%s)", db_name())
    except Exception as exc:  # noqa: BLE001
        logger.warning("Mongo unavailable: %s", exc)
        _mongo = None
    return _mongo


def close_mongo() -> None:
    global _mongo
    if _mongo is not None:
        _mongo.close()
    _mongo = None


def mongo() -> Any:
    return _mongo


def collection(name: str) -> Optional[Any]:
    """A collection of the configured database, or None when Mongo is down."""
    if _mongo is None:
        return None
    return _mongo[db_name()][name]


def cors_origins() -> List[str]:
    raw = os.environ.get("CORS_ORIGINS", "*").strip()
    if raw == "*":
        return ["*"]
    return [o.strip() for o in raw.split(",") if o.strip()]


def optional_api_key() -> Optional[str]:
    k = os.environ.get("API_SERVICE_KEY", "").strip()
    return k or None


def verify_service_key(x_api_key: Optional[str] = Header(default=None)) -> None:
    expected = optional_api_key()
    if not expected:
        return
    if not x_api_key or x_api_key != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")
