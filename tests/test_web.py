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


def test_only_localhost_until_access_is_configured(client):
    c, _, _ = client
    assert c.get("/today", headers={"Host": "watson.awade.sh"}).status_code == 403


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
