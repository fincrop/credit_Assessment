"""MongoDBHelper reuses one client per process: no handshake, ping or index checks per request."""
from __future__ import annotations

import mongodb_helper as mh


class _FakeClient:
    opened = 0

    def __init__(self, uri, **kw):
        _FakeClient.opened += 1
        self.admin = self
        self.closed = False

    def command(self, name):
        return {"ok": 1}

    def __getitem__(self, name):
        return _FakeDb()

    def close(self):
        self.closed = True


class _FakeDb:
    def __getitem__(self, name):
        return object()


def test_helpers_share_one_client_and_check_indexes_once(monkeypatch):
    calls = []
    monkeypatch.setattr(mh, "MongoClient", _FakeClient)
    monkeypatch.setattr(mh, "_CLIENTS", {})
    monkeypatch.setattr(mh, "_INDEXED", set())
    monkeypatch.setattr(mh.MongoDBHelper, "_ensure_indexes", lambda self: calls.append(1))
    _FakeClient.opened = 0
    a = mh.MongoDBHelper("mongodb://example/x")
    client = a.client
    a.close()
    b = mh.MongoDBHelper("mongodb://example/x")
    assert _FakeClient.opened == 1 and b.client is client and not client.closed
    assert calls == [1]
