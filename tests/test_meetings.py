import pytest

from watson import ai, db
from watson.core import WatsonError, projects, reviews, tasks
from watson.model import me
from watson.sources import matching, meetings


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "watson.db")
    projects.create_project(c, me("t"), "pdfEddie", "own_product", key="PE")
    yield c
    c.close()


def extraction(same=None, items=(), notes=True, title="pdfEddie weekly"):
    return {"is_meeting_notes": notes, "same_meeting_id": same,
            "meeting": {"title": title, "date": db.today(), "start_time": "10:00",
                        "attendees": ["Awadesh", "Vishal"]},
            "summary": "Release planning.", "items": list(items)}


def item(title, owner="me", key="PE", **kw):
    return {"title": title, "owner": owner, "owner_name": kw.get("owner_name"), "project_key": key,
            "due_date": kw.get("due"), "priority": kw.get("priority"), "details": "", "quote": title}


def fake_ai(responses):
    """Extraction calls pop from `responses`; matching calls get `match` (set later)."""
    state = {"match": {"matches": []}}

    def ask(prompt, schema, **kw):
        return responses.pop(0) if schema is meetings.EXTRACT_SCHEMA else state["match"]
    return ask, state


def test_meeting_notes_end_to_end(conn, monkeypatch):
    responses = [
        extraction(items=[item("Send the 1.2.1 build to QA", due="2026-12-01", priority="high"),
                          item("Update the pricing page", owner="other", owner_name="Vishal"),
                          item("Decide the launch date", owner="unclear", key=None)]),
    ]
    ask, state = fake_ai(responses)
    monkeypatch.setattr(ai, "ask_json", ask)

    n1 = meetings.ingest(conn, "gemini", "Notes by Gemini ... Awadesh to send the 1.2.1 build to QA by Monday",
                         title="pdfEddie weekly", account="awadesh@simplifys.com", external_id="doc1")
    r = meetings.process_note(conn, n1["id"])
    assert r["status"] == "done" and r["created"] == 1 and r["to_review"] == 1 and r["for_others"] == 1
    (t,) = [t for t in tasks.list_tasks(conn, project="PE")]
    assert t["ref"] == "PE-1" and t["priority"] == "high" and t["due_date"] == "2026-12-01"
    assert t["source_url"].endswith(f"/meetings/{r['meeting_id']}") and t["auto_detected"]

    # The same call again via Claude: grouped into the same meeting, the reworded item is matched.
    responses.append(extraction(same=r["meeting_id"], items=[item("Share build 1.2.1 with QA")]))
    state["match"] = {"matches": [{"item": "n1", "task_id": t["id"], "confidence": 0.95, "reason": "same"}]}
    n2 = meetings.ingest(conn, "claude", "Claude summary: Awadesh will share build 1.2.1 with QA.",
                         external_id="claude-77")
    r2 = meetings.process_note(conn, n2["id"])
    assert meetings.received(conn, "claude", ["claude-77", "claude-78"]) == {"claude-77"}
    assert meetings.received(conn, "gemini", ["claude-77"]) == set()
    assert r2["meeting_id"] == r["meeting_id"] and r2["created"] == 0 and r2["same_meeting"]
    assert len(tasks.list_tasks(conn, project="PE")) == 1
    m = meetings.get_meeting(conn, r["meeting_id"])
    assert {n["channel"] for n in m["notes"]} == {"gemini", "claude"} and [x["ref"] for x in m["tasks"]] == ["PE-1"]

    # Unclear owner -> Review; Add creates it in the Inbox (no project matched).
    (rv,) = [x for x in reviews.list_reviews(conn) if x["kind"] == "meeting_item"]
    assert rv["payload"]["title"] == "Decide the launch date"
    reviews.resolve(conn, me("board"), rv["id"], "add")
    assert [t["title"] for t in tasks.list_tasks(conn, project="IN")] == ["Decide the launch date"]


def test_not_meeting_notes_and_duplicates(conn, monkeypatch):
    ask, _ = fake_ai([extraction(notes=False)])
    monkeypatch.setattr(ai, "ask_json", ask)
    n = meetings.ingest(conn, "email", "Weekly newsletter: ten tips for productivity and more", sender="news@x.com")
    assert meetings.process_note(conn, n["id"])["status"] == "ignored"
    again = meetings.ingest(conn, "email", "Weekly  newsletter: ten tips for productivity and more")
    assert again["duplicate"] and again["id"] == n["id"]
    with pytest.raises(WatsonError):
        meetings.ingest(conn, "fax", "x" * 50)


def test_failed_extraction_is_retried_and_changes_nothing(conn, monkeypatch):
    def boom(*a, **k):
        raise ai.AIError("timeout")
    monkeypatch.setattr(ai, "ask_json", boom)
    n = meetings.ingest(conn, "manual", "Pasted notes from the client call about invoices")
    for _ in range(4):
        meetings.process_pending(conn)
    note = meetings.get_note(conn, n["id"])
    assert note["status"] == "error" and note["attempts"] == 3 and meetings.list_meetings(conn) == []
    meetings.retry(conn, n["id"])
    assert meetings.get_note(conn, n["id"])["status"] == "pending"


def test_meeting_sources_are_not_polled(conn):
    from watson.sources import sync
    meetings._create_meeting(conn, {"title": "x", "date": "2026-11-28", "start_time": None, "attendees": []})
    assert sync.sync_all(conn) == []  # pdfEddie has no repos; the meeting source isn't synced


def test_minutes_written_from_all_notes_and_my_edits_kept(conn, monkeypatch):
    prompts = []
    responses = [extraction(items=[item("Send the build to QA")]), extraction(same=1)]

    def ask(prompt, schema, **kw):
        if schema is meetings.MINUTES_SCHEMA:
            prompts.append(prompt)
            return {"minutes": f"Minutes of meeting: pdfEddie weekly\nversion {len(prompts)}"}
        return responses.pop(0) if schema is meetings.EXTRACT_SCHEMA else {"matches": []}
    monkeypatch.setattr(ai, "ask_json", ask)

    n1 = meetings.ingest(conn, "gemini", "Gemini notes: Awadesh sends the build to QA", external_id="d1")
    mid = meetings.process_note(conn, n1["id"])["meeting_id"]
    assert meetings.write_pending_minutes(conn) == [{"meeting": "pdfEddie weekly", "status": "done"}]
    assert meetings.get_meeting(conn, mid)["minutes"].endswith("version 1")
    assert "Gemini notes" in prompts[0] and "Date:" in prompts[0]

    # a second copy of the notes: rewritten with both copies
    n2 = meetings.ingest(conn, "claude", "Claude summary: the build goes to QA Monday", external_id="c1")
    meetings.process_note(conn, n2["id"])
    meetings.write_pending_minutes(conn)
    assert "Gemini notes" in prompts[1] and "Claude summary" in prompts[1]

    # my edit stays when more notes arrive; Rewrite replaces it
    meetings.save_minutes(conn, me("t"), mid, "My minutes")
    with conn:
        conn.execute("UPDATE meetings SET minutes_status = 'pending' WHERE id = ? AND minutes_edited = 0", (mid,))
    assert meetings.write_pending_minutes(conn) == []
    assert meetings.get_meeting(conn, mid)["minutes"] == "My minutes"
    meetings.rewrite_minutes(conn, mid)
    meetings.write_pending_minutes(conn)
    m = meetings.get_meeting(conn, mid)
    assert m["minutes"].endswith("version 3") and not m["minutes_edited"]
