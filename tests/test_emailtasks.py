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


def test_forwards_sent_as_material_go_into_the_related_tasks_details(env, monkeypatch):
    conn, src, gm, calls = env
    T1, T2, T3 = "1796200000000", "1796200060000", "1796200120000"  # a minute apart
    gm.threads = {
        "F1": [msg("F1a", "Abhishek <ab@x.com>", "Fwd: RFQ 1500mm BFV", "---- Forwarded ----\nQuote please", at=T1)],
        "M1": [msg("M1a", "Abhishek <ab@x.com>", "CRM panel report", "Sample client emails forwarded for the test.", at=T2)],
        "F2": [msg("F2a", "Abhishek <ab@x.com>", "Fwd: ACV00029", "---- Forwarded ----\nQuote ACV00029", at=T3)],
    }
    seen = []

    def ask(prompt, schema, **kw):
        if schema is not emailtasks.SCHEMA:
            return {"matches": []}
        seen.append(prompt)
        base = {"reason": "x", "details": "d", "priority": None, "due_date": None, "project_key": "PE",
                "resolved": False, "actionable": True, "part_of": None}
        if "Subject: CRM panel report" in prompt or "CRM panel report\n" in prompt.split("=== THREAD ===")[1]:
            return {**base, "title": "Reply to Abhishek: CRM test findings"}
        rel = prompt.split("RELATED THREADS (")[1].split("=== THREAD ===")[0]
        n = next((line.split(".")[0] for line in rel.splitlines() if "CRM panel report" in line), None)
        res = {**base, "title": "Sample: " + ("RFQ" if "RFQ" in prompt.split("=== THREAD ===")[1] else "ACV"),
               "part_of": n}
        return res
    monkeypatch.setattr(ai, "ask_json", ask)
    emailtasks.configure(conn, me("t"), src["id"], SINCE)
    emailtasks.collect(conn, gm, projects.get_source(conn, src["id"]))
    out = emailtasks.process_pending(conn)
    assert any(r.get("defer") for r in out)  # F1 came first and waited for M1
    (main,) = tasks.list_tasks(conn, project="PE")  # material is not a task of its own
    assert main["title"] == "Reply to Abhishek: CRM test findings"
    assert main["details"].startswith("d\n\nSupporting emails:\n- Sample: RFQ: d (2026-12-02) https://mail")
    assert "#all/F1" in main["details"] and "- Sample: ACV" in main["details"] and "#all/F2" in main["details"]
    assert "not triaged yet" in seen[0] and "Reply to Abhishek: CRM test findings" in seen[-1]

    # New mail on the main thread rewrites its details; the supporting emails stay listed.
    gm.threads["M1"].append(msg("M1b", "Abhishek <ab@x.com>", "Re: CRM panel report", "Fixed the upload.",
                                at="1796200300000"))
    emailtasks.collect(conn, gm, projects.get_source(conn, src["id"]))
    emailtasks.process_pending(conn)
    details = tasks.get_task(conn, main["ref"])["details"]
    assert details.count("Supporting emails:") == 1 and "#all/F1" in details and "#all/F2" in details


def test_after_a_gap_archived_unlabelled_mail_is_read_too(env):
    conn, src, gm, calls = env
    src = emailtasks.configure(conn, me("t"), src["id"], SINCE)
    emailtasks.collect(conn, gm, src)
    assert gm.queries[-1].startswith("in:inbox")  # first pass: inbox only
    src = projects.get_source(conn, src["id"])
    emailtasks.collect(conn, gm, src)
    assert gm.queries[-1].startswith("in:inbox")  # next pass soon after: inbox only
    projects.update_source(conn, src["id"], state={"email_tasks_through": "2026-01-01T00:00:00Z"})
    emailtasks.collect(conn, gm, projects.get_source(conn, src["id"]))
    q = gm.queries[-1]  # Watson was offline: the missed hours include archived mail without a label
    assert q.startswith("{in:inbox has:nouserlabels} -in:sent") and "-category:promotions" in q


def test_new_mail_on_a_thread_whose_task_i_deleted_changes_nothing(env):
    conn, src, gm, calls = env
    src = emailtasks.configure(conn, me("t"), src["id"], SINCE)
    emailtasks.collect(conn, gm, src)
    emailtasks.process_pending(conn)
    tasks.delete_task(conn, me("t"), "PE-1")
    n = len(calls)
    gm.threads["T1"].append(msg("A2", "Jane <jane@x.com>", "Re: Export broken", "Still failing."))
    emailtasks.collect(conn, gm, projects.get_source(conn, src["id"]))
    (r,) = emailtasks.process_pending(conn)
    assert r["status"] == "ignored" and len(calls) == n  # no AI call, no error
    assert not tasks.list_tasks(conn, project="PE")
