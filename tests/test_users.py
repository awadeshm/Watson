import pytest
from fastapi.testclient import TestClient

from watson import ai, db
from watson.core import WatsonError, activity, oauth, projects, reviews, tasks, users
from watson.model import me, watson
from watson.sources import meetings

OWNER, PAL = "boss@example.com", "pal@example.com"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("WATSON_OWNER_EMAIL", OWNER)
    monkeypatch.setenv("WATSON_OWNER_NAME", "Boss Person")
    path = tmp_path / "watson.db"
    real_connect = db.connect
    monkeypatch.setattr(db, "connect", lambda p=None: real_connect(path))
    c = real_connect(path)
    projects.create_project(c, me("t"), "pdfEddie", "own_product", key="PE")
    users.seed(c)
    users.add_user(c, me("t"), PAL, "Pal Friend")
    users.set_project_access(c, me("t"), PAL, projects.get_project(c, "PE")["id"], True)
    yield c
    c.close()


def test_each_person_has_a_private_inbox(conn):
    with users.acting(OWNER):
        mine = tasks.add_task(conn, me("board"), "Call the bank")
        shared = tasks.add_task(conn, me("board"), "Ship 2.0", project="PE")
    with users.acting(PAL):
        theirs = tasks.add_task(conn, me("mcp"), "Book flights")
        assert theirs["ref"] == "INP-1" and theirs["project_name"] == "Inbox (Pal)"
        assert tasks.add_task(conn, me("mcp"), "Pack", project="inbox")["ref"] == "INP-2"
        refs = {t["ref"] for t in tasks.list_tasks(conn)}
        assert refs == {"INP-1", "INP-2", "PE-1"}  # not the owner's Inbox
        with pytest.raises(WatsonError):
            tasks.get_task(conn, mine["ref"])
        with pytest.raises(WatsonError):  # can't move a task into someone else's Inbox
            tasks.update_task(conn, me("board"), shared["ref"], project_id=mine["project_id"])
        assert "Inbox" not in {p["name"] for p in projects.list_projects(conn)}
    with users.acting(OWNER):
        assert mine["ref"] == "IN-1"
        assert {t["ref"] for t in tasks.list_tasks(conn)} == {"IN-1", "PE-1"}
        with pytest.raises(WatsonError):
            tasks.get_task(conn, theirs["ref"])
    # The system (scheduler, CLI) sees everything.
    assert len(tasks.list_tasks(conn)) == 4


def test_activity_records_who_and_hides_private_changes(conn):
    with users.acting(PAL):
        t = tasks.add_task(conn, me("board"), "Book flights")
        tasks.update_task(conn, me("board"), "PE" and t["ref"], status="in_progress")
        shared = tasks.add_task(conn, me("board"), "Fix login", project="PE")
    tasks.update_task(conn, watson("git"), shared["ref"], title="Fix the login bug")  # automated -> owner
    rows = activity.recent(conn)
    by = {(r["entity_id"], r["action"]): r["user"] for r in rows if r["entity"] == "task"}
    assert by[(shared["id"], "create")] == PAL and by[(shared["id"], "update")] == OWNER
    with users.acting(OWNER):
        seen = {r["entity_id"] for r in activity.recent(conn) if r["entity"] == "task"}
        assert seen == {shared["id"]}
    with users.acting(PAL):
        assert {r["entity_id"] for r in activity.recent(conn) if r["entity"] == "task"} == {t["id"], shared["id"]}


def test_meeting_notes_belong_to_whoever_sent_them(conn, monkeypatch):
    prompts = []

    def ask(prompt, schema, **kw):
        prompts.append(prompt)
        if schema is not meetings.EXTRACT_SCHEMA:
            return {"matches": []}
        return {"is_meeting_notes": True, "same_meeting_id": None,
                "meeting": {"title": "Sync", "date": "2026-11-28", "start_time": "10:00", "attendees": []},
                "summary": "s", "items": [
                    {"title": "Send the deck", "owner": "me", "owner_name": None, "project_key": None,
                     "due_date": None, "priority": None, "details": "", "quote": ""},
                    {"title": "Decide budget", "owner": "unclear", "owner_name": None, "project_key": None,
                     "due_date": None, "priority": None, "details": "", "quote": ""}]}
    monkeypatch.setattr(ai, "ask_json", ask)
    with users.acting(PAL):
        n = meetings.ingest(conn, "claude", "Pal will send the deck after the sync call today.")
    assert n["user"] == PAL
    meetings.process_pending(conn)  # scheduler: no current user, runs as the note's person
    assert "Pal Friend (pal@example.com)" in prompts[0] and "if it is Pal's" in prompts[0]
    with users.acting(PAL):
        (m,) = meetings.list_meetings(conn)
        assert [t["ref"] for t in meetings.get_meeting(conn, m["id"])["tasks"]] == ["INP-1"]
        assert [r["kind"] for r in reviews.list_reviews(conn)] == ["meeting_item"]
    with users.acting(OWNER):
        assert meetings.list_meetings(conn) == [] and reviews.list_reviews(conn) == []
        with pytest.raises(WatsonError):
            meetings.get_meeting(conn, m["id"])
        # The same text from the owner is their own copy, not a duplicate of Pal's
        assert not meetings.ingest(conn, "manual", "Pal will send the deck after the sync call today.")["duplicate"]


def test_removed_user_loses_access_and_connectors(conn):
    assert users.is_allowed(conn, PAL) and users.is_allowed(conn, OWNER)
    with pytest.raises(WatsonError):
        users.remove_user(conn, me("t"), OWNER)
    users.remove_user(conn, me("t"), PAL)
    assert not users.is_allowed(conn, PAL)


def test_mcp_acts_as_the_connected_person(conn, monkeypatch):
    from watson import service
    monkeypatch.setattr(service, "RUN_SCHEDULER", False)
    client = oauth.register_client(conn, ["https://claude.ai/cb"], "Claude")
    # Issue tokens for PAL directly through the code flow.
    import base64, hashlib, secrets
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = dict({"client_id": client["client_id"], "redirect_uri": "https://claude.ai/cb",
                                          "response_type": "code", "code_challenge": challenge,
                                          "code_challenge_method": "S256", "state": "s"})
    code = oauth.create_code(conn, me("board"), params, PAL)
    tok = oauth.exchange_code(conn, client["client_id"], code, "https://claude.ai/cb", verifier)
    h = {"Host": "watson-mcp.awade.sh", "Cf-Ray": "x", "Authorization": f"Bearer {tok['access_token']}",
         "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    with TestClient(service.app) as c:
        r = c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                            "params": {"name": "add_task", "arguments": {"title": "Ring the vet"}}})
        assert r.status_code == 200, r.text
        assert "INP-1" in r.text
        users.remove_user(conn, me("t"), PAL)
        assert c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).status_code == 401
    (row,) = [a for a in activity.recent(conn) if a["entity"] == "task"]
    assert row["user"] == PAL and row["via"] == "mcp"


def test_members_see_only_enabled_projects_owner_sees_all(conn):
    secret = projects.create_project(conn, me("t"), "Client X", "client", key="CX")
    t = tasks.add_task(conn, me("board"), "Draft the contract", project="CX")
    with users.acting(PAL):
        assert {p["key"] for p in projects.list_projects(conn)} == {"PE"}
        for call in (lambda: projects.get_project(conn, "CX"), lambda: tasks.get_task(conn, t["ref"]),
                     lambda: tasks.add_task(conn, me("mcp"), "Sneak in", project="CX")):
            with pytest.raises(WatsonError):
                call()
        assert not any(r["entity_id"] == secret["id"] for r in activity.recent(conn) if r["entity"] == "project")
    with users.acting(OWNER):
        assert {"PE", "CX", "IN"} <= {p["key"] for p in projects.list_projects(conn)} | {"IN"}
        with pytest.raises(WatsonError):  # the owner can't share someone's private Inbox, or with themselves
            users.set_project_access(conn, me("board"), OWNER, secret["id"], True)
    users.set_project_access(conn, me("board"), PAL, secret["id"], True)
    with users.acting(PAL):
        assert tasks.get_task(conn, t["ref"])["title"] == "Draft the contract"
    users.set_project_access(conn, me("board"), PAL, secret["id"], False)
    with users.acting(PAL):
        assert {p["key"] for p in projects.list_projects(conn)} == {"PE"}


def test_company_members_see_all_its_projects_and_its_general_project(conn):
    from watson.core import companies
    kreg = companies.create_company(conn, me("t"), "Kreg", key="KREG", team=["Rachit", " Prantik", "Rachit"])
    assert kreg["team"] == ["Rachit", "Prantik"] and kreg["key"] == "KREG"
    general = projects.get_project(conn, "KREG")
    assert general["name"] == "Kreg (general)" and general["is_general"] and general["company_name"] == "Kreg"
    perse = projects.create_project(conn, me("t"), "The Perse School", "client", key="PERSE")
    companies.set_project_company(conn, me("t"), "PERSE", "kreg")
    t = tasks.add_task(conn, me("board"), "Send proposal", project="PERSE")
    with pytest.raises(WatsonError):  # the general project can't leave its company
        companies.set_project_company(conn, me("t"), "KREG", None)
    with users.acting(PAL):
        assert {p["key"] for p in projects.list_projects(conn)} == {"PE"}
        assert companies.list_companies(conn) == []
    companies.set_member(conn, me("t"), "Kreg", PAL, True)
    with users.acting(PAL):
        assert {p["key"] for p in projects.list_projects(conn)} == {"PE", "KREG", "PERSE"}
        assert tasks.get_task(conn, t["ref"])["title"] == "Send proposal"
        (c,) = companies.list_companies(conn)
        assert set(companies.project_ids(conn, c["id"])) == {general["id"], perse["id"]}
        assert [x["ref"] for x in tasks.list_tasks(conn, project=companies.project_ids(conn, c["id"]))] == [t["ref"]]
    companies.set_member(conn, me("t"), "Kreg", PAL, False)
    with users.acting(PAL):
        assert {p["key"] for p in projects.list_projects(conn)} == {"PE"}
    with pytest.raises(WatsonError):
        companies.set_member(conn, me("t"), "Kreg", OWNER, True)
    companies.set_member(conn, me("t"), "Kreg", PAL, True)
    users.remove_user(conn, me("t"), PAL)
    assert companies.get_company(conn, "kreg")["members"] == []
