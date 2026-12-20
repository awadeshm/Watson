import subprocess

import pytest

from watson import ai, config, db
from watson.core import WatsonError, projects, reviews, tasks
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


def test_parse_repo_github_and_gitlab():
    from watson.core.projects import parse_repo
    assert parse_repo("8apps-co/pdfEddie") == ("github.com/8apps-co/pdfEddie",
                                                "https://github.com/8apps-co/pdfEddie.git")
    assert parse_repo("git@github.com:8apps-co/pdfEddie.git")[0] == "github.com/8apps-co/pdfEddie"
    assert parse_repo("https://gitlab.com/saas-insights/admin") == (
        "gitlab.com/saas-insights/admin", "https://gitlab.com/saas-insights/admin.git")
    assert parse_repo("git@gitlab.com:saas-insights/team/app.git")[0] == "gitlab.com/saas-insights/team/app"
    for bad in ["https://evil.example/a/b", "a/b/c", "https://gitlab.com/onlyone", "x"]:
        with pytest.raises(WatsonError):
            parse_repo(bad)


def test_gitlab_mirror_name_links_and_credentials():
    from watson.sources import git
    a = git.GitAdapter()
    assert a.mirror_path({"locator": "github.com/8apps-co/pdfEddie"}).name == "8apps-co__pdfEddie.git"
    assert a.mirror_path({"locator": "gitlab.com/saas-insights/admin"}).name == \
        "gitlab.com__saas-insights__admin.git"
    env = git._credential_env()
    assert env["GIT_CONFIG_KEY_0"] == "credential.https://gitlab.com.helper"
    assert "-s watson-gitlab -w" in env["GIT_CONFIG_VALUE_0"]
    from watson.sources.base import Snapshot
    snap = Snapshot("h", "r", {"mode": "tasksmd", "branch": "main",
                               "files": {"TASKS.md": "## To do\n- [ ] Ship it\n"}})
    items = a.extract(None, {"locator": "gitlab.com/saas-insights/admin"}, snap, 1)
    assert items[0].url == "https://gitlab.com/saas-insights/admin/-/blob/main/TASKS.md#L2"


def test_icon_picking_and_paths(monkeypatch, tmp_path):
    from watson.sources import projectmeta as pm
    html = (b'<html><head><link rel="icon" href="/favicon-16.png" sizes="16x16">'
            b'<link rel="apple-touch-icon" href="/apple.png" sizes="180x180"></head></html>')
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
    fetched = []

    def fake_get(url, limit):
        fetched.append(url)
        if url == "https://site.example.com":
            return html, "text/html", url
        return png, "image/png", url
    monkeypatch.setattr(pm, "_get", fake_get)
    data, ext = pm.fetch_icon("https://site.example.com")
    assert ext == "png" and fetched[1] == "https://site.example.com/apple.png"
    assert pm._kind(b"<html>", "text/html") is None
    monkeypatch.setattr(pm, "ICON_DIR", tmp_path)
    name = pm.save_icon({"key": "SI"}, data, ext)
    assert pm.icon_path(name) == tmp_path / name
    assert pm.icon_path("../watson.db") is None and pm.icon_path("x.html") is None


def test_app_store_icon_uses_lookup(monkeypatch):
    from watson.sources import projectmeta as pm
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    calls = []

    def fake_get(url, limit):
        calls.append(url)
        if "lookup" in url:
            return b'{"results": [{"artworkUrl512": "https://is1.mzstatic.com/a.png"}]}', "text/javascript", url
        return png, "image/png", url
    monkeypatch.setattr(pm, "_get", fake_get)
    assert pm.fetch_icon("https://apps.apple.com/my/app/baby-sleep-white-noise-machine/id381501546")[1] == "png"
    assert calls[0] == "https://itunes.apple.com/lookup?id=381501546&country=my"


def test_discovery_without_tasks_asks_nothing(repo, monkeypatch):
    conn, push, sid = repo
    calls = []
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: calls.append(a) or {"task_files": [], "tasks": []})
    push({"main.py": "print(1)\n"})  # no candidate files at all: no AI, no review
    assert sync.sync_source(conn, sid)["status"] == "ok" and calls == []
    assert projects.get_source(conn, sid)["config"]["task_files_status"] == "none_found"
    push({"main.py": "print(1)\n", "NOTES.md": "Just notes, nothing to do.\n"})
    assert sync.sync_source(conn, sid)["status"] == "ok" and len(calls) == 1  # looked, found none
    assert reviews.list_reviews(conn) == []
    assert sync.sync_source(conn, sid)["status"] == "skipped" and len(calls) == 1  # unchanged: no AI


def test_rejected_task_files_pause_quietly(repo, monkeypatch):
    conn, push, sid = repo
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: {
        "task_files": [{"path": "TODO.md", "why": "todo list"}],
        "tasks": [{"file": "TODO.md", "line": 1, "title": "Fix login", "status": "todo", "priority": None,
                   "due_date": None, "blocked_reason": None, "details": ""}]})
    push({"TODO.md": "- [ ] Fix login\n"})
    sync.sync_source(conn, sid)
    (review,) = reviews.list_reviews(conn)
    reviews.resolve(conn, me("board"), review["id"], "reject")
    push({"TODO.md": "- [ ] Fix login\n- [ ] More\n"})
    r = sync.sync_source(conn, sid)
    assert r["status"] == "skipped" and projects.get_source(conn, sid)["last_error"] is None


def test_github_webhooks_are_added_once_per_org_or_repo(monkeypatch):
    from watson.sources import ghhooks
    monkeypatch.setenv("WATSON_GITHUB_WEBHOOK_SECRET", "s3cret")
    hooks, calls = {"orgs/8apps-co": [], "repos/awadeshm/Watson": []}, []

    def fake_gh(*args, body=None):
        calls.append((args[0], body))
        if args[0].startswith("users/"):
            return {"type": "User" if args[0] == "users/awadeshm" else "Organization"}
        path = args[0].split("/hooks")[0]
        if body:
            hooks[path].append({"config": {"url": body["config"]["url"]}})
            assert body["events"] == ["push"] and body["config"]["secret"] == "s3cret"
            return {}
        return hooks[path]
    monkeypatch.setattr(ghhooks, "_gh", fake_gh)

    src = lambda loc, **cfg: {"locator": loc, "kind": "git", "config": cfg}
    assert ghhooks.config_for(src("github.com/8apps-co/pdfEddie"))["webhook"] == "org"
    assert ghhooks.config_for(src("github.com/8apps-co/emailEddie"))["webhook"] == "org"
    assert len(hooks["orgs/8apps-co"]) == 1  # one org hook covers both
    assert ghhooks.config_for(src("github.com/awadeshm/Watson"))["webhook"] == "repo"
    assert ghhooks.config_for(src("gitlab.com/x/y")) is None
    assert ghhooks.config_for(src("github.com/8apps-co/pdfEddie", webhook="org")) is None
    assert ghhooks.covered(src("github.com/8apps-co/pdfEddie", webhook="org"))

    def failing(*args, body=None):
        raise RuntimeError("needs admin:org_hook")
    monkeypatch.setattr(ghhooks, "_gh", failing)
    cfg = ghhooks.config_for(src("github.com/neo42-co/baby"))
    assert "webhook" not in cfg and "admin:org_hook" in cfg["webhook_error"]
    assert ghhooks.config_for(src("github.com/neo42-co/baby", **cfg)) is None  # retried tomorrow


def test_covered_repos_are_polled_less_often(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "watson.db")
    monkeypatch.setenv("WATSON_GITHUB_WEBHOOK_SECRET", "s3cret")
    p = projects.create_project(conn, me("t"), "pdfEddie", "own_product", key="PE")
    a = projects.link_repo(conn, me("t"), p["slug"], "8apps-co/pdfEddie")
    b = projects.link_repo(conn, me("t"), p["slug"], "8apps-co/emailEddie")
    projects.update_source(conn, a["id"], config={**a["config"], "webhook": "org"}, last_run_at=db.now())
    projects.update_source(conn, b["id"], last_run_at=db.now())
    synced = []
    monkeypatch.setattr(sync, "sync_source", lambda conn, sid, *a, **k: synced.append(sid) or {})
    sync.sync_all(conn, covered_every=3600)
    assert synced == [b["id"]]
    synced.clear()
    sync.sync_all(conn)  # on demand: everything
    assert synced == [a["id"], b["id"]]
    assert sync.sync_locator(conn, "github.com/8APPS-co/pdfeddie") and synced[-1] == a["id"]


def test_steps_of_one_piece_of_work_become_subtasks(tmp_path, monkeypatch):
    from watson.sources import matching
    from watson.sources.base import SourceItem
    conn = db.connect(tmp_path / "watson.db")
    p = projects.create_project(conn, ME, "Live", "personal", repos=["acme/live"])
    src = projects.get_source(conn, p["sources"][0]["id"])
    item = lambda t: SourceItem(ref=f"chat {t}", title=t, status="todo")
    # one batch: the box, its IAM policy and sending its ID are one piece of work
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: {"matches": [], "parts": [
        {"item": "n2", "parent": "n1", "confidence": 0.9, "reason": "step"},
        {"item": "n3", "parent": "n2", "confidence": 0.9, "reason": "step"},
        {"item": "n4", "parent": "n1", "confidence": 0.6, "reason": "maybe"}]})
    r = matching.reconcile(conn, ME, src, [item("Set up tunnel box"), item("Update IAM policy for it"),
                                           item("Send Vasu the instance ID"), item("Renew the domain")],
                           None, removals=False, group=True)
    assert (r["created"], r["grouped"]) == (4, 2)
    top = tasks.list_tasks(conn, project=p["id"], top_level=True)
    assert sorted(t["title"] for t in top) == ["Renew the domain", "Set up tunnel box"]
    box = next(t for t in top if t["title"] == "Set up tunnel box")
    assert sorted(t["title"] for t in tasks.list_tasks(conn, parent=box["id"])) == \
        ["Send Vasu the instance ID", "Update IAM policy for it"]

    # a later message adds a step of the open task: a subtask, not a new task
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: {"matches": [], "parts": [
        {"item": "n1", "parent": str(box["id"]), "confidence": 0.95, "reason": "step"}]})
    r = matching.reconcile(conn, ME, src, [item("Open port 22 on the box SG")], None, removals=False, group=True)
    assert r["grouped"] == 1 and len(tasks.list_tasks(conn, parent=box["id"])) == 3

    # without group (task files) parts are ignored
    r = matching.reconcile(conn, ME, src, [item("Write docs")], None, removals=False)
    assert r["grouped"] == 0 and tasks.get_task(conn, tasks.list_tasks(conn, search="Write docs")[0]["id"])["parent_id"] is None


def test_a_new_mention_of_done_work_matches_it_and_leaves_it_done(tmp_path, monkeypatch):
    from watson import ai, db
    from watson.core import projects, tasks
    from watson.model import me, watson
    from watson.sources import matching
    from watson.sources.base import SourceItem
    conn = db.connect(tmp_path / "w.db")
    p = projects.create_project(conn, me("cli"), "Kreg", "client", "medium", key="kreg")
    done = tasks.add_task(conn, me("cli"), "Send call log data to Rachit", project="kreg")
    tasks.update_task(conn, me("cli"), done["ref"], status="done")
    seen = {}

    def fake(prompt, schema):
        seen["prompt"] = prompt
        return {"matches": [{"item": "n1", "task_id": done["id"], "confidence": 0.9, "reason": "same"}], "parts": []}
    monkeypatch.setattr(ai, "ask_json", fake)
    sid = conn.execute("INSERT INTO sources (kind, locator, name, config, created_at)"
                       " VALUES ('meeting', 'm1', 'Meeting', '{}', '2026-12-20T00:00:00Z')").lastrowid
    source = {"id": sid, "project_id": None, "kind": "meeting", "name": "Meeting"}
    item = SourceItem(ref="meeting 1", title="Send call logs to Rachit", status="todo", project_id=None)
    s = matching.reconcile(conn, watson("meeting"), source, [item], run_id=None, removals=False, group=True)
    assert s["created"] == 0 and "[done]" in seen["prompt"]
    assert tasks.get_task(conn, done["ref"])["status"] == "done"
