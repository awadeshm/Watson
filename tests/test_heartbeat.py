import httpx

from watson import heartbeat


def test_status_fails_only_when_every_sync_failed():
    assert heartbeat.status([])
    assert heartbeat.status([{"status": "error"}, {"status": "skipped"}])
    assert not heartbeat.status([{"status": "error"}, {"status": "error"}])


def test_ping(monkeypatch):
    sent = []
    monkeypatch.setattr(httpx, "post", lambda url, **kw: sent.append((url, kw["content"])))
    heartbeat.ping([{"status": "ok"}], url="")
    assert not sent  # unset = off
    heartbeat.ping([{"status": "ok"}, {"status": "error"}], url="https://hc.example/abc/")
    heartbeat.ping([{"status": "error"}], url="https://hc.example/abc")
    assert sent == [("https://hc.example/abc", b"2 sources, 1 failed"),
                    ("https://hc.example/abc/fail", b"1 sources, 1 failed")]

    def offline(url, **kw):
        raise httpx.ConnectError("unreachable")
    monkeypatch.setattr(httpx, "post", offline)
    heartbeat.ping([{"status": "ok"}], url="https://hc.example/abc")  # no exception
