import pytest
from fastapi.testclient import TestClient

from watson import db
from watson.core import projects, reviews, tasks
from watson.model import me, watson
from watson.web import routes

H = {"X-Watson": "1"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "watson.db"
    real_connect = db.connect
    monkeypatch.setattr(db, "connect", lambda p=None: real_connect(path))
    monkeypatch.setattr(routes, "_sync_soon", lambda: None)
    from watson import service
    c = TestClient(service.app, base_url="http://localhost")
    conn = real_connect(path)
    p = projects.create_project(conn, me("t"), "pdfEddie", "own_product", key="PE")
    src = projects.link_repo(conn, me("t"), "pe", "8apps-co/pdfEddie")
    t = tasks.create_source_task(conn, watson("git"), title="Ship it", project_id=p["id"],
                                 source_id=src["id"], source_url="https://x", priority="high")
    yield c, conn, t
    conn.close()


def test_pages_render(client):
    c, _, t = client
    for url in ["/today", "/board", "/board?project=pe", "/list?sort=due&dir=desc", "/projects",
                "/projects/pe", "/projects/new", f"/tasks/{t['ref']}", "/tasks/new", "/review",
                "/activity"]:
        assert c.get(url).status_code == 200, url
    assert c.get("/tasks/PE-99").status_code == 404


def test_only_localhost_until_access_is_configured(client, monkeypatch):
    c, _, _ = client
    monkeypatch.delenv("WATSON_ACCESS_AUD", raising=False)
    assert c.get("/today", headers={"Host": "watson.awade.sh"}).status_code == 403
    assert c.get("/today", headers={"Host": "evil.example"}).status_code == 403
    # Through the tunnel, a spoofed localhost Host is not local.
    assert c.get("/today", headers={"Cf-Ray": "x"}).status_code == 403


def test_board_requires_owner_access_jwt(client, monkeypatch):
    import time
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from watson.web import auth
    c, conn, _ = client
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    team = "kk.cloudflareaccess.com"
    monkeypatch.setenv("WATSON_ACCESS_TEAM_DOMAIN", team)
    monkeypatch.setenv("WATSON_ACCESS_AUD", "aud123")
    monkeypatch.setenv("WATSON_OWNER_EMAIL", "Me@Example.com")

    class FakeJWKS:
        def get_signing_key_from_jwt(self, token):
            return type("K", (), {"key": key.public_key()})
    monkeypatch.setattr(auth, "_jwks", lambda _team: FakeJWKS())

    def token(email="me@example.com", aud="aud123", iss=f"https://{team}", signer=key, exp=3600):
        return jwt.encode({"email": email, "aud": aud, "iss": iss, "exp": int(time.time()) + exp},
                          signer, algorithm="RS256")

    def get(tok):
        h = {"Host": "watson.awade.sh", "Cf-Ray": "x"}
        if tok:
            h["Cf-Access-Jwt-Assertion"] = tok
        return c.get("/today", headers=h).status_code

    assert get(token()) == 200
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for bad in [None, token(email="someone@else.com"), token(aud="other"), token(iss="https://x"),
                token(exp=-10), token(signer=other_key), "garbage"]:
        assert get(bad) == 403
    # Cookie works too (browser navigation)
    c.cookies.set("CF_Authorization", token())
    assert c.get("/today", headers={"Host": "watson.awade.sh"}).status_code == 200
    c.cookies.clear()
    # A board user gets the board and the MCP consent page, but not Settings
    from watson.core import users
    users.add_user(conn, me("t"), "pal@example.com", "Pal")
    h = {"Host": "watson.awade.sh", "Cf-Ray": "x", "Cf-Access-Jwt-Assertion": token(email="pal@example.com")}
    assert c.get("/today", headers=h).status_code == 200
    assert c.get("/settings", headers=h).status_code == 403
    assert c.get("/oauth/google/callback", headers=h).status_code == 403
    assert c.get("/oauth/authorize", headers=h).status_code != 403
    assert get(token(email="someone@else.com")) == 403


def test_mcp_host_only_serves_mcp_paths(client, monkeypatch):
    c, _, _ = client
    monkeypatch.delenv("WATSON_GITHUB_WEBHOOK_SECRET", raising=False)
    h = {"Host": "watson-mcp.awade.sh", "Cf-Ray": "x"}
    assert c.get("/today", headers=h).status_code == 404
    assert c.post("/api/sync", headers={**h, **H}).status_code == 404
    assert c.post("/hooks/github", headers=h).status_code == 404  # webhook secret unset


def test_writes_need_header_and_go_through_core(client):
    c, conn, t = client
    assert c.post(f"/api/tasks/{t['ref']}", json={"status": "done"}).status_code == 403
    r = c.post(f"/api/tasks/{t['ref']}", json={"status": "in_progress"}, headers=H)
    assert r.json()["applied"] == {"status": "in_progress"}
    task = tasks.get_task(conn, t["ref"])
    assert task["user_fields"] == ["status"]  # only what I changed becomes mine
    assert c.post(f"/api/tasks/{t['ref']}", json={"due_date": "soon"}, headers=H).status_code == 400

    r = c.post("/api/tasks", json={"title": "Call bank", "priority": "low"}, headers=H)
    assert r.json()["ref"] == "IN-1"
    r = c.post("/api/projects", json={"name": "Curate", "type": "client", "repos": ""}, headers=H)
    assert r.json()["slug"] == "curate"


def test_review_buttons(client):
    c, conn, t = client
    tasks.mark_removed_from_source(conn, watson("git"), t["id"])
    rid = reviews.list_reviews(conn)[0]["id"]
    assert c.post(f"/api/reviews/{rid}", json={"decision": "archive"}, headers=H).status_code == 200
    assert tasks.get_task(conn, t["ref"])["status"] == "archived"


def test_inbox_page_moves_tasks_and_done_is_never_overdue(client):
    c, conn, t = client
    a = tasks.add_task(conn, me("t"), "Sort me", due_date="2020-01-01")
    page = c.get("/inbox").text
    assert a["ref"] in page and "Move to" in page and 'value="pdfeddie"' in page
    assert f'aria-label="Status of {a["ref"]}"' in page and "data-inbox-bulk-status" in page
    r = c.post(f"/api/tasks/{a['ref']}", json={"project_id": "pdfeddie"}, headers=H)
    assert r.status_code == 200 and r.json()["ref"].startswith("PE-")
    assert "Inbox zero" in c.get("/inbox").text
    moved = r.json()["ref"]
    assert "Overdue" in c.get("/list").text
    c.post(f"/api/tasks/{moved}", json={"status": "done"}, headers=H)
    board = c.get("/board?project=pdfeddie").text
    assert "Overdue" not in board and "Done today" in board


def test_project_pick_persists_across_pages(client):
    c, conn, t = client
    other = tasks.add_task(conn, me("t"), "Inbox thing")
    assert other["ref"] in c.get("/list").text
    c.get("/board?project=pdfeddie")  # pick in the header
    for path in ("/list", "/today", "/board"):
        html = c.get(path).text
        assert other["ref"] not in html, path
    assert 'value="pdfeddie" selected' in c.get("/projects").text  # shown on every page
    c.get("/list?project=")  # All projects
    assert other["ref"] in c.get("/list").text


def test_subtasks_on_task_page_and_board(client):
    c, conn, t = client
    r = c.post("/api/tasks", json={"title": "Check fonts", "parent": t["ref"]}, headers=H)
    sub = r.json()["ref"]
    page = c.get(f"/tasks/{t['ref']}").text
    assert "Check fonts" in page and "Add a subtask" in page and "0/1" in page
    assert t["ref"] in c.get(f"/tasks/{sub}").text  # breadcrumb back to the parent
    board = c.get("/board").text
    assert t["ref"] in board and f'data-subs-host data-ref="{sub}"' not in board  # cards: parents only
    assert f'<div class="sub-row " data-ref="{sub}">' in board  # ...with the subtask in its panel
    lst = c.get("/list").text
    assert f'data-subs-host data-ref="{sub}"' not in lst and f'data-ref="{sub}"' in lst
    c.post(f"/api/tasks/{t['ref']}", json={"status": "done"}, headers=H)
    assert f'data-subs-host data-ref="{sub}"' in c.get("/list").text  # parent closed: listed on its own


def test_tags_on_pages_and_filters(client):
    c, conn, t = client
    c.post(f"/api/tasks/{t['ref']}", json={"tags": "iOS, web"}, headers=H)
    r = c.post("/api/tasks", json={"title": "Android widget", "project": "pe", "tags": "android"}, headers=H)
    other = r.json()["ref"]
    page = c.get(f"/tasks/{t['ref']}").text
    assert 'value="ios, web"' in page and 'data-tag="android"' in page  # suggestions from the project
    board = c.get("/board?tag=ios").text
    assert f'data-ref="{t["ref"]}"' in board and f'data-ref="{other}"' not in board and "#android" in board
    lst = c.get("/list?tag=android").text
    assert other in lst and f'>{t["ref"]}<' not in lst


def test_sync_button_follows_the_picked_project(client, monkeypatch):
    c, conn, t = client
    synced, everything = [], []
    monkeypatch.setattr(routes, "_sync_project", synced.append)
    monkeypatch.setattr(routes, "_sync_soon", lambda: everything.append(1))
    assert 'data-post="/api/sync" title="Check all' in c.get("/projects").text
    assert c.post("/api/sync", headers=H).json()["message"] == "Sync started" and everything == [1]
    html = c.get("/board?project=pdfeddie").text
    assert """data-body='{"project": "pdfeddie"}'""" in html
    r = c.post("/api/sync", json={"project": "pdfeddie"}, headers=H).json()
    import time; time.sleep(0.1)
    assert r["message"] == "Syncing pdfEddie" and synced == [[t["project_id"]]] and everything == [1]
    projects.create_project(conn, me("t"), "Curate", "client")
    assert "no linked repos" in c.post("/api/sync", json={"project": "curate"}, headers=H).json()["message"]


def test_github_push_syncs_only_that_repo(client, monkeypatch):
    import hashlib, hmac, json
    from watson import service
    c, _, _ = client
    monkeypatch.setenv("WATSON_GITHUB_WEBHOOK_SECRET", "s3cret")
    pushed = []
    monkeypatch.setattr(service, "_sync_pushed", pushed.append)
    body = json.dumps({"ref": "refs/heads/main", "repository": {"full_name": "8apps-co/pdfEddie"}}).encode()
    sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    h = {"Host": "watson-mcp.awade.sh", "Cf-Ray": "x", "X-Hub-Signature-256": sig, "Content-Type": "application/json"}
    assert c.post("/hooks/github", content=body, headers={**h, "X-GitHub-Event": "ping"}).status_code == 200
    assert c.post("/hooks/github", content=body, headers={**h, "X-GitHub-Event": "push"}).status_code == 200
    import time; time.sleep(0.1)
    assert pushed == ["github.com/8apps-co/pdfEddie"]
    assert c.post("/hooks/github", content=body, headers={**h, "X-GitHub-Event": "push",
                  "X-Hub-Signature-256": "sha256=bad"}).status_code == 401


def test_claude_token_reminder(client, monkeypatch):
    from watson import mcp_server
    c, _, _ = client
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "x")
    monkeypatch.setenv("WATSON_CLAUDE_TOKEN_DATE", db.today())
    page = c.get("/settings/general").text
    assert "Active" in page and "claude setup-token" in page
    assert "How to renew" not in c.get("/today").text
    from datetime import date, timedelta
    monkeypatch.setenv("WATSON_CLAUDE_TOKEN_DATE", (date.fromisoformat(db.today()) - timedelta(days=350)).isoformat())
    assert "How to renew" in c.get("/today").text and "Renew soon" in c.get("/settings/general").text


def test_board_and_list_are_one_view_with_shared_filters(client):
    c, conn, t = client
    tasks.add_task(conn, me("t"), "Write docs", project="pe", priority="low")
    for view in ("board", "list"):
        html = c.get(f"/{view}?q=ship&priority=high").text
        assert "Ship it" in html and "Write docs" not in html, view
        # the switch keeps the filters
        other = "list" if view == "board" else "board"
        assert f'href="/{other}?priority=high&amp;q=ship"' in html
    assert "Write docs" in c.get("/board?priority=low").text
    # Tasks in the nav opens the view used last
    c.get("/list")
    assert c.get("/tasks?q=x", follow_redirects=False).headers["location"] == "/list?q=x"
    c.get("/board")
    assert c.get("/tasks", follow_redirects=False).headers["location"] == "/board"


def test_inbox_holds_the_review_queue_with_project_filter(client):
    c, conn, t = client
    other = projects.create_project(conn, me("t"), "Perse", "client", key="PERSE")
    src = projects.get_source(conn, t["source_id"])
    rid = reviews.open_review(conn, "whatsapp_item", source_id=src["id"], payload={
        "jid": "x@g.us", "chat": "Perse x Kreg", "title": "Check the login bug", "details": "",
        "due_date": None, "priority": None, "project_id": None})
    dup = reviews.open_review(conn, "possible_duplicate", task_id=t["id"], source_id=src["id"],
                              payload={"other_task_id": t["id"], "reason": "same"})
    html = c.get("/inbox?project=").text
    assert "Check the login bug" in html and "Keep both" in html and "Add as mine" in html
    assert "data-inbox-delete" in html and "Discard: not a real task" in html
    assert c.get("/review", follow_redirects=False).headers["location"] == "/inbox#decide"

    # pick a project for the unclear item: it's then listed under that project
    assert c.post(f"/api/reviews/{rid}/project", headers=H, json={"project": "perse"}).status_code == 200
    assert [r["id"] for r in reviews.list_reviews(conn, project_id=other["id"])] == [rid]
    html = c.get("/inbox?project=perse").text
    assert "Check the login bug" in html and "same as" not in html
    assert [r["id"] for r in reviews.list_reviews(conn, project_id=t["project_id"])] == [dup]


def test_origin_filter_lists_the_sources_tasks_come_from(client):
    from watson.web import routes
    c, conn, t = client
    assert routes.origin({"source_kind": None}) == "manual"
    assert routes.origin({"source_kind": "git", "source_locator": "gitlab.com/a/b"}) == "git"
    assert routes.origin({"source_kind": "google"}) == "email"
    html = c.get("/list?project=").text
    assert "GitHub / GitLab (1)" in html and '<option value="whatsapp"' not in html  # only origins with tasks
    tasks.add_task(conn, me("t"), "Write docs", project="pe")
    html = c.get("/list?project=&origin=git").text
    assert "Ship it" in html and "Write docs" not in html
    html = c.get("/list?project=&origin=manual").text
    assert "Write docs" in html and "Ship it" not in html
    # Counts match what the page shows: subtasks and old Done tasks aren't cards on the Board.
    tasks.add_task(conn, me("t"), "Step one", project="pe", parent=t["ref"])
    old = tasks.add_task(conn, me("t"), "Long done", project="pe")
    tasks.update_task(conn, me("t"), old["ref"], status="done", completed_on="2020-01-01")
    html = c.get("/board?project=").text
    assert "Added by hand (1)" in html
    html = c.get("/list?project=").text
    # The List shows a subtask on its own when its parent isn't listed (here: another origin).
    assert "Added by hand (2)" in html
    assert "Step one" in c.get("/list?project=&origin=manual").text


def test_companies_group_projects_on_the_board_and_settings(client):
    from watson.core import companies
    c, conn, t = client
    companies.create_company(conn, me("t"), "8apps", key="EAPP")
    r = c.post("/api/companies/8apps/projects", json={"project": "pe"}, headers=H)
    assert r.status_code == 200 and projects.get_project(conn, "pe")["company_name"] == "8apps"
    tasks.add_task(conn, me("t"), "Pricing page", project="EAPP")
    html = c.get("/board?project=@8apps&who=all").text
    assert "Ship it" in html and "Pricing page" in html and 'value="@8apps" selected' in html
    assert '<optgroup label="8apps">' in html
    html = c.get("/projects").text
    assert 'id="8apps"' in html and "8apps (general)" in html
    assert c.get("/settings/companies").status_code == 200
    assert c.post("/api/companies", json={"name": "Kreg", "team": "Rachit, Prantik"}, headers=H).status_code == 200
    assert companies.get_company(conn, "kreg")["team"] == ["Rachit", "Prantik"]
    assert c.post("/api/projects/pe", json={"company": ""}, headers=H).status_code == 200
    assert projects.get_project(conn, "pe")["company_id"] is None
