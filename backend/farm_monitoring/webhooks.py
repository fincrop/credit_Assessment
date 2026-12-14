"""Signed webhooks (WP8): ``alert.created`` events to client endpoints.

Each delivery is a JSON POST with:

    X-FI-Event-Id   the alert_id (stable: the same alert is the same event; receivers dedupe on it)
    X-FI-Event      alert.created | ping
    X-FI-Timestamp  unix seconds
    X-FI-Signature  sha256=<hex HMAC-SHA256 of "<timestamp>.<raw body>" with the subscription secret>

Receivers recompute the HMAC over the timestamp and the raw body and reject a mismatch or a
timestamp older than a few minutes. Delivery is idempotent on (webhook, event): a delivered
event is never sent again. A failed attempt is retried within the dispatch (backoff), the
event stays ``pending`` for the next dispatch, and it becomes ``failed`` after MAX_ATTEMPTS.
Only alerts created after a subscription are sent to it, so a new webhook does not replay
the whole history. Alerts are risk windows; the payload says so.

Address safety (D-5): a webhook host must resolve only to public addresses, checked at
registration and again at every send. The send connects to the address it just checked
(TLS still verified against the host name), so a DNS answer that changes between the check
and the connection cannot reach a private address; redirects are not followed.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import socket
import time
from datetime import datetime, timezone
from typing import Callable, Optional
from urllib.parse import urlparse

from fi_platform.storage import Alert, Storage, WebhookDelivery, WebhookSubscription

logger = logging.getLogger(__name__)

EVENT_ALERT_CREATED = "alert.created"
MAX_ATTEMPTS = 6                    # over all dispatches; then the delivery is "failed"
ATTEMPTS_PER_DISPATCH = 3
BACKOFF_SECONDS = (0, 2, 8)
TIMEOUT_SECONDS = 10
ALLOW_HTTP_ENV = "FI_WEBHOOK_ALLOW_HTTP"   # "1": allow http:// to localhost (development only)

# (status_code or None, error or None)
Sender = Callable[[str, bytes, dict], tuple[Optional[int], Optional[str]]]


class WebhookUrlError(ValueError):
    pass


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def check_url(url: str) -> str:
    """https to a public host; http only to localhost when FI_WEBHOOK_ALLOW_HTTP=1 (development)."""
    u = urlparse(url)
    host = (u.hostname or "").lower()
    if not host:
        raise WebhookUrlError("the URL has no host")
    local = host in ("localhost", "127.0.0.1", "::1")
    dev = os.environ.get(ALLOW_HTTP_ENV) == "1"
    if local and not dev:
        raise WebhookUrlError("the URL points to this machine (allowed only in development)")
    if u.scheme == "http":
        if not (local and dev):
            raise WebhookUrlError("use https (http is allowed only to localhost in development)")
    elif u.scheme != "https":
        raise WebhookUrlError("use https")
    if not local:
        public_addresses(host)                       # raises for a private or unresolvable host
    return url


def _is_public(ip: ipaddress._BaseAddress) -> bool:
    mapped = getattr(ip, "ipv4_mapped", None)
    return bool((mapped or ip).is_global)


def public_addresses(host: str, port: int = 443,
                     resolve: Optional[Callable[[str, int], list[str]]] = None) -> list[str]:
    """Every address the host resolves to; WebhookUrlError unless all are public (D-5)."""
    resolve = resolve or _resolve
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addrs = [str(literal)]
    else:
        try:
            addrs = resolve(host, port)
        except OSError as exc:
            raise WebhookUrlError(f"the host does not resolve ({exc.__class__.__name__})") from exc
    if not addrs:
        raise WebhookUrlError("the host does not resolve")
    bad = [a for a in addrs if not _is_public(ipaddress.ip_address(a))]
    if bad:
        raise WebhookUrlError("the URL points to a private address" if literal is not None
                              else "the host resolves to a private address")
    return addrs


def _resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({i[4][0].split("%")[0] for i in infos})


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def verify(secret: str, timestamp: str, body: bytes, signature: str) -> bool:
    """What a receiver does (also used in tests)."""
    return hmac.compare_digest(sign(secret, timestamp, body), signature)


def _http_send(url: str, body: bytes, headers: dict) -> tuple[Optional[int], Optional[str]]:
    """POST to the URL through an address checked just now (pinned; no redirects)."""
    import http.client
    import ssl

    try:
        check_url(url)
    except WebhookUrlError as exc:
        return None, f"blocked: {exc}"
    u = urlparse(url)
    host = u.hostname or ""
    port = u.port or (443 if u.scheme == "https" else 80)
    local = host.lower() in ("localhost", "127.0.0.1", "::1")
    try:
        ip = host if local else public_addresses(host, port)[0]
    except WebhookUrlError as exc:
        return None, f"blocked: {exc}"
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    all_headers = {"Content-Type": "application/json", "Host": u.netloc, **headers}
    try:
        if u.scheme == "https":
            ctx = ssl.create_default_context()

            class _Pinned(http.client.HTTPSConnection):
                def connect(self):          # the checked address; certificate checked for the host name
                    sock = socket.create_connection((ip, port), timeout=TIMEOUT_SECONDS)
                    self.sock = ctx.wrap_socket(sock, server_hostname=host)

            conn = _Pinned(host, port, timeout=TIMEOUT_SECONDS, context=ctx)
        else:
            conn = http.client.HTTPConnection(ip, port, timeout=TIMEOUT_SECONDS)
        try:
            conn.request("POST", path, body=body, headers=all_headers)
            resp = conn.getresponse()
            resp.read()
            code = resp.status
        finally:
            conn.close()
    except (OSError, http.client.HTTPException) as exc:
        return None, str(exc)[:200]
    return code, None if 200 <= code < 300 else f"HTTP {code}"


def alert_event(alert: Alert, parcel=None) -> dict:
    """The ``alert.created`` payload: the alert, the parcel's identifiers, and what it is (a risk window)."""
    data = alert.model_dump(mode="json", exclude={"delivered_at"})
    if parcel is not None:
        data["parcel"] = {"parcel_id": parcel.parcel_id, "external_ref": parcel.external_ref,
                          "farm_code": parcel.farm_code, "lgd": parcel.lgd.model_dump(mode="json")}
    return {"event_id": alert.alert_id, "type": EVENT_ALERT_CREATED,
            "created_at": alert.created_at.isoformat(), "data": data,
            "note": "A risk window or weather exposure from satellite and weather data; never a detection."}


def _attempt(hook: WebhookSubscription, event_id: str, event_type: str, payload: dict,
             sender: Sender) -> tuple[Optional[int], Optional[str]]:
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str).encode("utf-8")
    ts = str(int(time.time()))
    headers = {"X-FI-Event-Id": event_id, "X-FI-Event": event_type, "X-FI-Timestamp": ts,
               "X-FI-Signature": sign(hook.secret, ts, body)}
    return sender(hook.url, body, headers)


def deliver(store: Storage, hook: WebhookSubscription, event_id: str, event_type: str, payload: dict, *,
            parcel_id: Optional[str] = None, sender: Optional[Sender] = None,
            sleep: Callable[[float], None] = time.sleep) -> WebhookDelivery:
    """Send one event to one subscription, idempotently, with in-dispatch retries."""
    sender = sender or _http_send
    did = WebhookDelivery(webhook_id=hook.webhook_id, event_id=event_id).delivery_id
    d = store.deliveries.get(did) or WebhookDelivery(webhook_id=hook.webhook_id, tenant=hook.tenant,
                                                     event_id=event_id, event_type=event_type, parcel_id=parcel_id)
    if d.status in ("delivered", "failed"):
        return d
    for k in range(ATTEMPTS_PER_DISPATCH):
        if d.attempts >= MAX_ATTEMPTS:
            break
        if BACKOFF_SECONDS[min(k, len(BACKOFF_SECONDS) - 1)]:
            sleep(BACKOFF_SECONDS[min(k, len(BACKOFF_SECONDS) - 1)])
        code, err = _attempt(hook, event_id, event_type, payload, sender)
        d = d.model_copy(update={"attempts": d.attempts + 1, "last_status_code": code, "last_error": err})
        if code is not None and 200 <= code < 300:
            d = d.model_copy(update={"status": "delivered", "last_error": None,
                                     "delivered_at": datetime.now(timezone.utc)})
            break
    if d.status == "pending" and d.attempts >= MAX_ATTEMPTS:
        d = d.model_copy(update={"status": "failed"})
    return store.deliveries.put(d)


def dispatch_alerts(store: Storage, tenant: str, alerts: list[Alert], parcels: Optional[dict] = None, *,
                    sender: Optional[Sender] = None, sleep: Callable[[float], None] = time.sleep) -> dict:
    """Deliver ``alert.created`` for these alerts to the tenant's active subscriptions.

    An alert is marked delivered when every subscription that should get it has it."""
    hooks = [h for h in store.webhooks.for_tenant(tenant) if EVENT_ALERT_CREATED in h.events]
    out = {"delivered": 0, "pending": 0, "failed": 0, "subscriptions": len(hooks)}
    if not hooks:
        return out
    for alert in alerts:
        due = [h for h in hooks if alert.created_at >= h.created_at]
        if not due:
            continue
        payload = alert_event(alert, (parcels or {}).get(alert.parcel_id))
        done = True
        for h in due:
            d = deliver(store, h, alert.alert_id, EVENT_ALERT_CREATED, payload, parcel_id=alert.parcel_id,
                        sender=sender, sleep=sleep)
            out[d.status] = out.get(d.status, 0) + 1
            done = done and d.status == "delivered"
        if done:
            store.alerts.mark_delivered(alert.alert_id)
    return out


def dispatch_pending(store: Storage, tenant: str, *, limit: int = 200, sender: Optional[Sender] = None,
                     sleep: Callable[[float], None] = time.sleep) -> dict:
    """Retry undelivered alerts of the tenant's parcels (the next dispatch after a failure)."""
    parcels = {p.parcel_id: p for p in store.parcels.for_tenant(tenant, limit=5000)}
    pending = [a for a in store.alerts.undelivered(limit=limit) if a.parcel_id in parcels]
    return dispatch_alerts(store, tenant, pending, parcels, sender=sender, sleep=sleep)


def send_ping(store: Storage, hook: WebhookSubscription, *, sender: Optional[Sender] = None) -> WebhookDelivery:
    """A signed test event (``ping``), logged like any delivery."""
    event_id = "ping_" + secrets.token_hex(6)
    payload = {"event_id": event_id, "type": "ping", "created_at": datetime.now(timezone.utc).isoformat(),
               "note": "Test event from the Farm Intelligence console."}
    return deliver(store, hook, event_id, "ping", payload, sender=sender, sleep=lambda s: None)
