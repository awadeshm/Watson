import base64

import pytest

from watson import ai, db
from watson.core import projects, tasks
from watson.model import me
from watson.sources import emailtasks, google

SINCE = "2026-12-01"
T_DEC2 = "1796200000000"   # 2026-12-02 UTC
T_NOV = "1795000000000"    # 2026-11-19 UTC, before the start date


def b64(s):
    return base64.urlsafe_b64encode(s.encode()).decode()


def msg(mid, frm, subject, body, at=T_DEC2):
    return {"id": mid, "internalDate": at, "payload": {
        "headers": [{"name": "From", "value": frm}, {"name": "Subject", "value": subject},
                    {"name": "Date", "value": "Tue, 2 Dec 2026"}],
        "mimeType": "text/plain", "body": {"data": b64(body)}}}


class Resp:
    def __init__(self, data):
        self._d, self.status_code = data, 200

    def json(self):
        return self._d


class FakeGmail:
    def __init__(self):
        self.threads = {
            "T1": [msg("A1", "Jane <jane@x.com>", "Export broken", "PDF export fails on iPad, pdfEddie 3.2.\n\nOn Mon Jane wrote:\n> old")],
            "T2": [msg("B1", "News <news@shop.com>", "Big sale", "50% off everything")],
            "T3": [msg("C1", "Old <old@x.com>", "Old issue", "from November", at=T_NOV)],
        }
        self.queries = []

    def get(self, url, **params):
        if url.endswith("/messages"):
            self.queries.append(params["q"])
            out = []
            for tid, ms in self.threads.items():
                out += [{"id": m["id"], "threadId": tid} for m in reversed(ms)]
            return Resp({"messages": out})
        if "/messages/" in url:
            mid = url.rsplit("/", 1)[1]
            return Resp(next(m for ms in self.threads.values() for m in ms if m["id"] == mid))
        if "/threads/" in url:
            return Resp({"messages": self.threads[url.rsplit("/", 1)[1]]})
        raise AssertionError(url)


@pytest.fixture
def env(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "w.db")
    projects.create_project(conn, me("t"), "pdfEddie", "own_product", key="PE")
    with conn:
        conn.execute("INSERT INTO sources (kind, locator, name, project_id, config, created_at)"
                     " VALUES ('google', 'support@neo42.co', 'support@neo42.co', NULL, '{}', '2026-01-01T00:00:00Z')")
    src = projects.list_sources(conn, kind="google")[0]
    gm = FakeGmail()
    monkeypatch.setattr(google, "GoogleSession", lambda email: gm)
    calls = []

    def ask(prompt, schema, **kw):
        calls.append(prompt)
        if schema is not emailtasks.SCHEMA:
            return {"matches": []}
        base = {"reason": "x", "details": "Jane: PDF export fails on iPad (pdfEddie 3.2).", "priority": None,
                "due_date": None, "project_key": "PE", "resolved": False}
        if "Big sale" in prompt:
            return {**base, "actionable": False, "title": "", "project_key": None}
        if prompt.rstrip().endswith("We fixed it in 3.2.1."):
            return {**base, "actionable": True, "title": "ignored", "resolved": True}
        return {**base, "actionable": True, "title": "Reply to Jane: PDF export fails on iPad"}
    monkeypatch.setattr(ai, "ask_json", ask)
    yield conn, src, gm, calls
    conn.close()


def test_email_tasks_only_from_start_date_and_only_actionable(env):
    conn, src, gm, calls = env
    assert emailtasks.collect(conn, gm, src) == 0  # off until turned on
    src = emailtasks.configure(conn, me("t"), src["id"], SINCE)
    assert emailtasks.collect(conn, gm, src) == 2  # T3 is from November: never read
    assert "in:inbox" in gm.queries[-1] and "-category:promotions" in gm.queries[-1]

    out = emailtasks.process_pending(conn)
    assert sorted(r["status"] for r in out) == ["done", "ignored"]
    (t,) = tasks.list_tasks(conn, project="PE")
    assert t["title"] == "Reply to Jane: PDF export fails on iPad" and t["ref"] == "PE-1"
    assert t["source_url"] == "https://mail.google.com/mail/?authuser=support@neo42.co#all/T1"
    assert "> old" not in calls[0] and "wrote:" not in calls[0]  # quoted history dropped
    assert emailtasks.stats(conn, src["id"]) == {"n": 2, "tasks": 1, "ignored": 1, "waiting": 0}

    # Nothing new: nothing re-read. Then we reply and fix it: the task moves to Done.
    src = projects.get_source(conn, src["id"])
    assert emailtasks.collect(conn, gm, src) == 0 and emailtasks.process_pending(conn) == []
    gm.threads["T1"].append(msg("A2", "support@neo42.co", "Re: Export broken", "We fixed it in 3.2.1."))
    assert emailtasks.collect(conn, gm, projects.get_source(conn, src["id"])) == 1
    emailtasks.process_pending(conn)
    t = tasks.get_task(conn, "PE-1")
    assert t["status"] == "done" and conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1

    # I reopen it; a new message that doesn't resolve anything leaves my status alone
    tasks.update_task(conn, me("t"), "PE-1", status="in_progress")
    gm.threads["T1"].append(msg("A3", "Jane <jane@x.com>", "Re: Export broken", "Still failing on iPad mini."))
    emailtasks.collect(conn, gm, projects.get_source(conn, src["id"]))
    emailtasks.process_pending(conn)
    assert tasks.get_task(conn, "PE-1")["status"] == "in_progress"


def test_turning_off(env):
    conn, src, gm, _ = env
    emailtasks.configure(conn, me("t"), src["id"], SINCE)
    emailtasks.collect(conn, gm, projects.get_source(conn, src["id"]))
    emailtasks.configure(conn, me("t"), src["id"], None)
    assert all(r.get("status") != "done" for r in emailtasks.process_pending(conn))
    assert tasks.list_tasks(conn, project="PE") == []
