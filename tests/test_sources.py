import subprocess

import pytest

from watson import ai, config, db
from watson.core import projects, reviews, tasks
from watson.core.projects import update_source
from watson.model import me
from watson.sources import matching, sync, tasksmd

ME = me("test")

TASKS_MD = """---
task_files:
  - tasks/a.md: area
---
## In progress
- [ ] Ship 2.0 · priority: high · due: 2026-12-01 · effort: 90m
  - upload the build
## Blocked
- [ ] Review by Apple · blocked-by: Apple
## To do
"""


def test_parser():
    fm, _, _ = tasksmd.split_frontmatter(TASKS_MD)
    assert tasksmd.task_files(fm) == ["tasks/a.md"]
    items = tasksmd.parse_file("TASKS.md", TASKS_MD, lambda p, l: f"{p}#L{l}")
    assert [(i.title, i.status) for i in items] == [("Ship 2.0", "in_progress"),
                                                    ("Review by Apple", "blocked")]
    ship = items[0]
    assert (ship.priority, ship.due_date, ship.effort_hours, ship.details) == (
        "high", "2026-12-01", 1.5, "upload the build")
    assert ship.url == "TASKS.md#L6"
    assert items[1].blocked_reason == "Apple"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "REPOS_DIR", tmp_path / "data" / "repos")
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
    (work / "tasks").mkdir()

    def push(files: dict):
        for path, text in files.items():
            (work / path).write_text(text)
        subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(work), "commit", "-qm", "x"], check=True)
        subprocess.run(["git", "-C", str(work), "push", "-q", "origin", "HEAD:main"], check=True,
                       capture_output=True)

    conn = db.connect(tmp_path / "watson.db")
    p = projects.create_project(conn, ME, "Live", "personal", repos=["acme/live"])
    update_source(conn, p["sources"][0]["id"], config={"url": str(origin)})
    return conn, push, p["sources"][0]["id"]


def test_sync_lifecycle(repo, monkeypatch):
    conn, push, sid = repo
    push({"TASKS.md": TASKS_MD, "tasks/a.md": "## To do\n- [ ] Dark mode\n"})
    r = sync.sync_source(conn, sid)
    assert (r["status"], r["created"]) == ("ok", 3)
    assert sync.sync_source(conn, sid)["status"] == "skipped"

    # I take over Ship 2.0's priority; the repo then marks it done and drops Dark mode.
    ship = next(t for t in tasks.list_tasks(conn) if t["title"] == "Ship 2.0")
    tasks.update_task(conn, ME, ship["id"], priority="low")
    calls = []
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: calls.append(a) or {"matches": []})
    push({"TASKS.md": TASKS_MD.replace("## In progress\n", "## In progress\n## Done\n")
          .replace("- [ ] Ship", "- [x] Ship"), "tasks/a.md": "## To do\n"})
    r = sync.sync_source(conn, sid)
    assert (r["status"], r["removed"], r["created"]) == ("ok", 1, 0)
    assert calls == []  # everything matched by fingerprint: no AI call
    ship = tasks.get_task(conn, ship["id"])
    assert (ship["status"], ship["priority"]) == ("done", "low")
    queue = reviews.list_reviews(conn)
    assert [q["task_title"] for q in queue] == ["Dark mode"]

    # Dark mode comes back reworded: AI matches it, and its review clears.
    dark = queue[0]["task_id"]
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: {"matches": [
        {"item": "n1", "task_id": dark, "confidence": 0.95, "reason": "same"}]})
    push({"tasks/a.md": "## To do\n- [ ] Add a dark theme\n"})
    r = sync.sync_source(conn, sid)
    assert (r["created"], r["ai_matched"], r["back"]) == (0, 1, 1)
    assert tasks.get_task(conn, dark)["title"] == "Add a dark theme"
    assert reviews.list_reviews(conn) == []


def test_failed_sync_keeps_data(repo, monkeypatch):
    conn, push, sid = repo
    push({"TASKS.md": TASKS_MD, "tasks/a.md": "## To do\n- [ ] Dark mode\n"})
    sync.sync_source(conn, sid)

    def boom(*a, **k):
        raise ai.AIError("claude unavailable")

    monkeypatch.setattr(ai, "ask_json", boom)
    push({"tasks/a.md": "## To do\n- [ ] Add a dark theme\n"})
    r = sync.sync_source(conn, sid)
    assert r["status"] == "error"
    assert projects.get_source(conn, sid)["last_error"].startswith("AIError")
    assert [t["title"] for t in tasks.list_tasks(conn) if t["title"].startswith(("Dark", "Add"))] == [
        "Dark mode"]
    # Next successful run retries the same change.
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: {"matches": []})
    assert sync.sync_source(conn, sid)["status"] == "ok"
    assert projects.get_source(conn, sid)["last_error"] is None


def test_fingerprint_ignores_punctuation_and_case():
    assert matching.fingerprint("Ship 2.0!") == matching.fingerprint("ship 2 0")
