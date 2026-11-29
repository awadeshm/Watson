import json
from datetime import UTC, datetime, timedelta

import pytest

from watson import db
from watson.sources import calendar, meetings

ME = "me@x.com"


def ev(i, start, title="pdfEddie weekly", minutes=30, **kw):
    end = start + timedelta(minutes=minutes)
    e = {"id": f"e{i}", "iCalUID": kw.get("uid", f"u{i}"), "summary": title, "status": "confirmed",
         "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()},
         "attendees": [{"email": ME, "self": True, "responseStatus": kw.get("rsvp", "accepted")},
                       {"email": "vishal@x.com"}], "hangoutLink": "https://meet.google.com/abc"}
    if kw.get("docs"):
        e["attachments"] = [{"fileId": d} for d in kw["docs"]]
    return e


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "w.db")
    with c:
        for acct in (ME, "me@y.com"):
            c.execute("INSERT INTO sources (kind, locator, name, project_id, config, created_at)"
                      " VALUES ('google', ?, ?, NULL, '{}', '2026-01-01T00:00:00Z')", (acct, acct))
    yield c
    c.close()


def test_filters_links_and_flags_missing_notes(conn):
    past = datetime.now(UTC).replace(microsecond=0) - timedelta(days=1)
    events = [ev(1, past, docs=["DOC1"]),                                  # notes arrive via its Gemini doc
              ev(2, past + timedelta(hours=3), "Client call with Acme"),   # notes arrive, matched by time + title
              ev(3, past + timedelta(hours=5), "Hiring sync"),             # no notes -> missing
              ev(4, past + timedelta(hours=6), "Declined thing", rsvp="declined"),
              {**ev(5, past), "start": {"date": "2026-11-28"}, "end": {"date": "2026-11-29"}},  # all-day
              ev(6, datetime.now(UTC) - timedelta(minutes=20), "Just ended")]  # within grace
    assert calendar.upsert(conn, 1, ME, events) == 4
    # the same Hiring sync also sits in my other calendar: shown once
    calendar.upsert(conn, 2, "me@y.com", [ev(7, past + timedelta(hours=5), "Hiring sync", uid="u3")])

    def meeting(title, start, doc=None):
        local = start.astimezone(__import__("watson.config", fromlist=["TZ"]).TZ)
        m = meetings._create_meeting(conn, {"title": title, "date": local.date().isoformat(),
                                            "start_time": local.strftime("%H:%M"), "attendees": ["Vishal"]})
        if doc:
            n = meetings.ingest(conn, "gemini", f"notes for {title} " * 5, external_id=f"gdoc:{doc}")
            conn.execute("UPDATE meeting_notes SET meeting_id = ? WHERE id = ?", (m["id"], n["id"]))
        return m

    m1 = meeting("Weekly sync", past, doc="DOC1")
    m2 = meeting("Acme client call", past + timedelta(hours=3, minutes=10))
    assert calendar.link(conn) == 2
    assert calendar.for_meeting(conn, m1["id"])["event_id"] == "e1"
    assert calendar.for_meeting(conn, m2["id"])["event_id"] == "e2"
    missing = calendar.missing_notes(conn)
    assert [m["title"] for m in missing] == ["Hiring sync"]
    calendar.dismiss(conn, missing[0]["id"])
    assert calendar.missing_notes(conn) == []
