import base64
import json

import pytest

from watson import db
from watson.core import WatsonError, projects
from watson.sources import google, meetings


class FakeResp:
    def __init__(self, data=None, text=""):
        self._data, self.text, self.status_code = data, text, 200

    def json(self):
        return self._data


def b64(s):
    return base64.urlsafe_b64encode(s.encode()).decode()


class FakeSession:
    calls = []

    def __init__(self, email):
        self.email = email

    def get(self, url, **params):
        FakeSession.calls.append((url, params))
        if url.endswith("/drive/v3/files"):
            return FakeResp({"files": [{"id": "D1" * 12, "name": "Product sync - 2026/11/28 10:00 GMT+05:30 - Notes by Gemini",
                                        "createdTime": "2026-11-28T05:00:00Z", "modifiedTime": "2026-11-28T05:40:00Z"}]})
        if url.endswith("/export"):
            return FakeResp(text="Summary\nAwadesh will ship 1.2.1 on Monday.\nNext steps\n- Awadesh: ship 1.2.1")
        if url.endswith("/messages"):
            return FakeResp({"messages": [{"id": "M2", "threadId": "T1"}, {"id": "M1", "threadId": "T1"},
                                          {"id": "G1", "threadId": "T2"}]})
        if url.endswith("/messages/G1"):
            return FakeResp({"internalDate": "1795900000000", "payload": {
                "headers": [{"name": "From", "value": "gemini-notes@google.com"}], "mimeType": "text/plain",
                "body": {"data": b64("Notes https://docs.google.com/document/d/" + "D1" * 12 + "/edit")}}})
        if "/messages/" in url:
            return FakeResp({"internalDate": "1795900000000", "payload": {
                "headers": [{"name": "Subject", "value": "Minutes: client call"}, {"name": "From", "value": "Priya <priya@x.com>"},
                            {"name": "Message-ID", "value": "<m1@x.com>"}],
                "mimeType": "multipart/alternative",
                "parts": [{"mimeType": "text/html", "body": {"data": b64("<p>Action items:<br>Awadesh to send the invoice</p>")}}]}})
        raise AssertionError(url)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    c = db.connect(tmp_path / "w.db")
    monkeypatch.setattr(google, "GoogleSession", FakeSession)
    with c:
        c.execute("INSERT INTO sources (kind, locator, name, project_id, config, created_at)"
                  " VALUES ('google', 'me@x.com', 'me@x.com', NULL, '{}', '2026-01-01T00:00:00Z')")
    yield c
    c.close()


def test_check_ingests_gemini_docs_and_meeting_emails(conn):
    src = projects.list_sources(conn, kind="google")[0]
    assert google.GoogleAdapter().check(conn, src) is None
    notes = conn.execute("SELECT channel, external_id, title, account FROM meeting_notes ORDER BY id").fetchall()
    # thread T1 -> only its latest message (M2); the Gemini email for doc D1 is skipped
    assert [tuple(n) for n in notes] == [("gemini", "gdoc:" + "D1" * 12, "Product sync", "me@x.com"),
                                         ("email", "gmail:T1:M2", "Minutes: client call", "me@x.com")]
    email = meetings.get_note(conn, 2)
    assert "Awadesh to send the invoice" in email["content"] and "<p>" not in email["content"]
    # Next pass: same items come back from Google, nothing new is stored; cursor moved on.
    src = projects.list_sources(conn, kind="google")[0]
    google.GoogleAdapter().check(conn, src)
    assert conn.execute("SELECT COUNT(*) FROM meeting_notes").fetchone()[0] == 2
    assert projects.get_source(conn, src["id"])["state"]["last_new"] == 0
    q = next(p["q"] for u, p in FakeSession.calls if u.endswith("/messages"))
    assert "gemini-notes@google.com" in q and "-category:promotions" in q and "after:" in q


def test_connect_requires_both_scopes(conn, monkeypatch):
    monkeypatch.setattr(google, "_client", lambda: ("cid", "secret"))
    url = google.auth_url()
    state = url.split("state=")[1].split("&")[0]
    idt = "x." + b64(json.dumps({"email": "Me@X.com"})).rstrip("=") + ".y"

    class R:
        status_code = 200

        def json(self):
            return {"scope": "openid email https://www.googleapis.com/auth/gmail.readonly",
                    "refresh_token": "r", "id_token": idt}
    monkeypatch.setattr(google.httpx, "post", lambda *a, **k: R())
    with pytest.raises(WatsonError, match="drive.readonly"):
        google.finish_connect(conn, None, "code", state)
    with pytest.raises(WatsonError, match="expired"):
        google.finish_connect(conn, None, "code", "forged-state")


def test_gmail_quota_is_a_retry_not_an_error(monkeypatch, tmp_path):
    import httpx
    from watson.core import SourceBusy
    from watson.sources import google

    class Http:
        def get(self, url, params=None):
            return httpx.Response(403, text='{"error": {"message": "Quota exceeded for quota metric"}}')
    g = google.GoogleSession.__new__(google.GoogleSession)
    g.http = Http()
    import pytest
    with pytest.raises(SourceBusy):
        g.get("https://gmail.googleapis.com/gmail/v1/users/me/messages")
