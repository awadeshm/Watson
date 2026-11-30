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


def test_skip_series_now_and_later(conn):
    base = datetime.now(UTC).replace(microsecond=0) - timedelta(days=3)
    daily = [{**ev(i, base + timedelta(days=i), "Daily Catchup"), "id": f"abc123_2026112{i}T034500Z", "iCalUID": f"d{i}"}
             for i in range(2)]
    calendar.upsert(conn, 1, ME, daily + [ev(9, base, "One-off")])
    first = next(m for m in calendar.missing_notes(conn) if m["title"] == "Daily Catchup")
    assert first["recurring"]
    calendar.dismiss(conn, first["id"], series=True)
    assert [m["title"] for m in calendar.missing_notes(conn)] == ["One-off"]
    # a later instance of the same series arrives on the next sync: skipped automatically
    calendar.upsert(conn, 1, ME, [{**ev(5, base + timedelta(days=2), "Daily Catchup"),
                                   "id": "abc123_20261128T034500Z", "iCalUID": "d5"}])
    assert [m["title"] for m in calendar.missing_notes(conn)] == ["One-off"]


def test_gemini_title_cleanup():
    import re
    from watson.sources import google
    name = "kreg.ai - Founder Catchup Timeblock – 2026/02/25 11:25 GMT+08:00 – Notes by Gemini"
    t = re.sub(r"\s*[-–—]\s*Notes by Gemini\s*$", "", name)
    t = re.sub(r"\s*[-–—]\s*\d{4}/\d{2}/\d{2}\s+\d{1,2}:\d{2}.*$", "", t).strip()
    assert t == "kreg.ai - Founder Catchup Timeblock"
    assert "–" in open(google.__file__).read()


def test_recurring_instances_link_one_by_one(conn):
    """Instances of a series share the iCalUID: notes for one day link only that
    day's instance, a meeting takes one event, and future instances stay unlinked."""
    from watson import config
    day1 = datetime.now(UTC).replace(microsecond=0) - timedelta(days=3)
    day2 = day1 + timedelta(days=1)
    series = [{**ev(i, d, "Founder Catchup", docs=[doc, "SERIES-DOC"]), "id": f"fc_{i}", "iCalUID": "fc"}
              for i, d, doc in ((1, day1, "D1"), (2, day2, "D2"), (3, day2 + timedelta(days=2), "D3"))]
    daily = {**ev(9, day1 + timedelta(minutes=40), "Daily Catchup"), "id": "dc_1", "iCalUID": "dc"}
    calendar.upsert(conn, 1, ME, series + [daily])
    local = day1.astimezone(config.TZ)
    m = meetings._create_meeting(conn, {"title": "Founder Catchup", "date": local.date().isoformat(),
                                        "start_time": (day1 + timedelta(minutes=45)).astimezone(config.TZ).strftime("%H:%M"),
                                        "attendees": ["Vishal"]})
    n = meetings.ingest(conn, "gemini", "notes for founder catchup " * 5, external_id="gdoc:D1")
    conn.execute("UPDATE meeting_notes SET meeting_id = ? WHERE id = ?", (m["id"], n["id"]))
    assert calendar.link(conn) == 1
    linked = [r["event_id"] for r in conn.execute("SELECT event_id FROM calendar_events WHERE meeting_id IS NOT NULL")]
    assert linked == ["fc_1"]
    assert {x["event_id"] for x in calendar.missing_notes(conn)} == {"fc_2", "dc_1"}
    calendar.dismiss(conn, next(x["id"] for x in calendar.missing_notes(conn) if x["event_id"] == "fc_2"))
    assert {x["event_id"] for x in calendar.missing_notes(conn)} == {"dc_1"}  # one instance, not the series
