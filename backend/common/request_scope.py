"""Who is asking, for every component behind the gateway (organisations, 28 Nov 2026).

The console's server-side proxy sends these headers; a browser never can, because
the gateway sits behind the service key. No headers means no restriction (Super
Admin, or a direct API client holding the service key).

  X-Scope-Org    only records of this organisation (an organisation head)
  X-Scope-User   only records this login created (a field executive, or no organisation)
  X-Actor        the login acting now: stamped as the creator of new records
  X-Actor-Org    the acting login's organisation: stamped on new records

``read_scope`` is an async FastAPI dependency: it runs in the request's own context,
so a sync endpoint (run in a worker thread with a copy of that context) sees the value
through ``current()``. Also home of the shared storage handle, so every component
uses one connection.
"""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from fastapi import Header


@dataclass(frozen=True)
class Scope:
    org: Optional[str] = None
    user: Optional[str] = None
    actor: Optional[str] = None
    actor_org: Optional[str] = None

    @property
    def restricted(self) -> bool:
        return bool(self.org or self.user)

    def sees(self, org_id: Optional[str], owner: Optional[str]) -> bool:
        """The record (its organisation and creator) is inside this scope."""
        if self.org and org_id != self.org:
            return False
        if self.user and owner != self.user:
            return False
        return True


_SCOPE: ContextVar[Scope] = ContextVar("request_scope", default=Scope())


def _clean(v: Optional[str]) -> Optional[str]:
    v = (v or "").strip()
    return v[:200] or None


async def read_scope(x_scope_org: Optional[str] = Header(default=None),
                     x_scope_user: Optional[str] = Header(default=None),
                     x_actor: Optional[str] = Header(default=None),
                     x_actor_org: Optional[str] = Header(default=None)) -> None:
    _SCOPE.set(Scope(_clean(x_scope_org), _clean(x_scope_user), _clean(x_actor), _clean(x_actor_org)))


def current() -> Scope:
    return _SCOPE.get()


def set_scope(scope: Scope):
    """For tests and background jobs: returns the token to reset with ``reset_scope``."""
    return _SCOPE.set(scope)


def reset_scope(token) -> None:
    _SCOPE.reset(token)


def tenant(x_tenant: Optional[str]) -> str:
    return (x_tenant or "default").strip() or "default"


@lru_cache(maxsize=1)
def shared_storage():
    """The one storage handle (Supabase when DATABASE_URL is set) every component uses."""
    from fi_platform.storage import storage_from_env

    return storage_from_env()
