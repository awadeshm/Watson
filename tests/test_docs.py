import subprocess

import pytest

from watson import config, db
from watson.core import WatsonError, docs, projects, users
from watson.core.projects import update_source
from watson.model import me, watson
from watson.sources import gitdocs, sync

ME = me("test")

INDEX = """---
project: Live
type: index
updated: 2026-12-26
include:
  - apps/*/README.md: one front page per app
---

# Docs

| Doc | What it covers |
|---|---|
| [deploy.md](deploy.md) | Deploying |
"""

DEPLOY = """---
title: Deploying Live
type: runbook
summary: How a change reaches users.
tags: Deploy, ops
status: current
updated: 2026-12-20
---

# Deploying Live

Run `make deploy`. See [the API](api/hmac.md#signing) and ![diagram](images/flow.png).
"""


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "w.db")
    projects.create_project(c, ME, "Live", "personal", key="LV")
    yield c
    c.close()


def test_parse_frontmatter_title_and_fallbacks():
    d = gitdocs.parse("docs/deploy.md", DEPLOY)
    assert (d["title"], d["type"], d["summary"], d["tags"], d["updated_on"]) == (
        "Deploying Live", "runbook", "How a change reaches users.", ["deploy", "ops"], "2026-12-20")
    assert d["body"].startswith("Run `make deploy`")  # the title heading isn't repeated in the body
    plain = gitdocs.parse("docs/setup-guide.md", "# Getting set up\n\nSteps.\n")
    assert (plain["title"], plain["type"], plain["body"]) == ("Getting set up", None, "Steps.\n")
    assert gitdocs.parse("docs/setup-guide.md", "Just text\n")["title"] == "Setup guide"
    assert gitdocs.parse("apps/web/README.md", "Text\n")["title"] == "Web"
    assert gitdocs.parse("docs/x.md", "---\ntype: weird\nstatus: nope\n---\nA\n")[
        "type"] == "notes"  # unknown types still count as docs


def test_frontmatter_that_is_not_valid_yaml_is_still_read():
    d = gitdocs.parse("docs/p.md", "---\ntitle: Publishing\ntype: runbook\nsummary: How it ships: versions, deploys\n"
                                   "tags: deploy\n---\n\n# Publishing\n\nText\n")
    assert (d["title"], d["type"], d["summary"], d["tags"], d["body"]) == (
        "Publishing", "runbook", "How it ships: versions, deploys", ["deploy"], "Text\n")
    assert gitdocs.include_globs("---\ntype: index\nsummary: a: b\ninclude:\n  - apps/*/README.md: x\n---\n") == [
        "apps/*/README.md"]


def test_doc_files_roots_and_include():
    listing = {"docs/a.md": "1", "docs/api/b.md": "2", "README.md": "3", "src/x.md": "4", "docs/img.png": "5"}
    assert gitdocs.doc_files(listing) == ("docs/", ["docs/a.md", "docs/api/b.md", "README.md"])
    assert gitdocs.doc_files({**listing, "dev-docs/README.md": "6"})[0] == "dev-docs/"
    assert gitdocs.include_globs(INDEX) == ["apps/*/README.md"]


def test_pages_written_in_watson(conn, monkeypatch):
    a = docs.create_doc(conn, ME, "Live", "Plans", "First draft")
    sub = docs.create_doc(conn, ME, None, "Q1", parent=a["id"])
    assert (sub["project_id"], sub["parents"]) == (a["project_id"], [{"id": a["id"], "title": "Plans"}])
    assert [c["title"] for c in docs.get_doc(conn, a["id"])["children"]] == ["Q1"]

    # Autosaves within 10 minutes are one version; append adds a paragraph.
    docs.update_doc(conn, ME, a["id"], body="Second draft")
    docs.update_doc(conn, ME, a["id"], append="More")
    assert docs.get_doc(conn, a["id"])["body"] == "Second draft\n\nMore\n"
    vs = docs.versions(conn, a["id"])
    assert len(vs) == 1
    monkeypatch.setattr(docs, "VERSION_GAP", docs.timedelta(0))
    docs.update_doc(conn, ME, a["id"], title="Plans 2027")
    first = docs.versions(conn, a["id"])[-1]["id"]
    assert len(docs.versions(conn, a["id"])) == 2
    assert docs.restore_version(conn, ME, a["id"], first)["title"] == "Plans"

    with pytest.raises(WatsonError):
        docs.update_doc(conn, ME, a["id"], parent=sub["id"])  # no loops
    with pytest.raises(WatsonError):
        docs.create_doc(conn, watson("git"), "Live", "x")  # only people write pages

    # Delete takes subpages along; restore brings both back.
    docs.delete_doc(conn, ME, a["id"])
    assert docs.list_docs(conn) == []
    with pytest.raises(WatsonError):
        docs.get_doc(conn, sub["id"])
    docs.restore_doc(conn, ME, a["id"])
    assert {d["title"] for d in docs.list_docs(conn)} == {"Plans", "Q1"}
    tree = docs.tree(conn, a["project_id"])
    assert [(g["kind"], [n["title"] for n in g["items"]]) for g in tree] == [("pages", ["Plans"])]
    assert tree[0]["items"][0]["children"][0]["title"] == "Q1"


def test_search_ranks_titles_and_respects_visibility(conn, monkeypatch):
    docs.create_doc(conn, ME, "Live", "Deploy runbook", "Steps to ship")
    docs.create_doc(conn, ME, "Live", "Notes", "We deploy on Fridays")
    old = docs.create_doc(conn, ME, "Live", "Deploying (old)", "")
    docs.update_doc(conn, ME, old["id"], status="outdated")
    assert [d["title"] for d in docs.search(conn, "depl")] == ["Deploy runbook", "Notes", "Deploying (old)"]
    assert "[[deploy]]" in docs.search(conn, "fridays deploy")[0]["snippet"].lower()
    assert docs.search(conn, '"; DROP') == []

    # A member sees pages of projects they may see only; private Inbox pages stay private.
    live = projects.get_project(conn, "Live")["id"]
    monkeypatch.setenv("WATSON_OWNER_EMAIL", "me@x.com")
    users.add_user(conn, ME, "sam@x.com", "Sam")
    t = users.set_current("me@x.com")
    docs.create_doc(conn, ME, "Inbox", "My diary")
    users.reset(t)
    t = users.set_current("sam@x.com")
    try:
        assert docs.search(conn, "deploy") == [] and docs.search(conn, "diary") == []
        users.set_project_access(conn, ME, "sam@x.com", live, True)
        assert len(docs.search(conn, "deploy")) == 3 and docs.search(conn, "diary") == []
    finally:
        users.reset(t)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "REPOS_DIR", tmp_path / "data" / "repos")
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)

    def push(files: dict):
        for path, text in files.items():
            f = work / path
            if text is None:
                f.unlink()
                continue
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(work), "commit", "-qm", "x"], check=True)
        subprocess.run(["git", "-C", str(work), "push", "-q", "origin", "HEAD:main"], check=True, capture_output=True)

    conn = db.connect(tmp_path / "watson.db")
    p = projects.create_project(conn, ME, "Live", "personal", repos=["acme/live"])
    sid = p["sources"][0]["id"]
    update_source(conn, sid, config={"url": str(origin)})
    yield conn, push, sid
    conn.close()


def test_repo_docs_sync(repo, monkeypatch):
    conn, push, sid = repo
    push({"README.md": "# Live\n\nThe app.\n", "docs/README.md": INDEX, "docs/deploy.md": DEPLOY,
          "docs/api/hmac.md": "# HMAC\n\n## Signing\n", "apps/web/README.md": "# Web app\n",
          "TASKS.md": "## To do\n- [ ] One\n", "src/notes.md": "not a doc\n"})
    sync.sync_source(conn, sid)
    assert docs.list_docs(conn) == []  # docs are off until switched on for the repo

    docs.set_source_docs(conn, ME, sid, True)
    sync.sync_source(conn, sid)
    paths = {d["path"]: d for d in docs.list_docs(conn, include_index=True)}
    assert set(paths) == {"README.md", "docs/README.md", "docs/deploy.md", "docs/api/hmac.md", "apps/web/README.md"}
    deploy = docs.get_doc(conn, paths["docs/deploy.md"]["id"])
    assert (deploy["editable"], deploy["type"], deploy["url"]) == (
        False, "runbook", "https://github.com/acme/live/blob/main/docs/deploy.md")
    assert [d["path"] for d in docs.list_docs(conn)] .count("docs/README.md") == 0  # the index isn't a page
    groups = docs.tree(conn, deploy["project_id"])
    assert groups[0]["front"]["path"] == "README.md"
    assert [d["title"] for d in groups[0]["items"]] == ["Deploying Live"]
    assert [name for name, _ in groups[0]["folders"]] == ["api", "apps/web"]
    with pytest.raises(WatsonError):
        docs.update_doc(conn, ME, deploy["id"], body="x")  # read-only: change the file in the repo

    # Unchanged repo: nothing read. A change updates one page; a removed file leaves.
    with monkeypatch.context() as m:
        m.setattr(docs, "apply_source_docs", lambda *a: pytest.fail("nothing changed"))
        sync.sync_source(conn, sid)
    push({"docs/deploy.md": DEPLOY.replace("make deploy", "make ship"), "docs/api/hmac.md": None})
    sync.sync_source(conn, sid)
    paths = {d["path"]: d for d in docs.list_docs(conn)}
    assert "docs/api/hmac.md" not in paths
    assert "make ship" in docs.get_doc(conn, paths["docs/deploy.md"]["id"])["body"]
    assert docs.search(conn, "ship")[0]["path"] == "docs/deploy.md"

    # Switching docs off (or unlinking the repo) takes its pages out.
    docs.set_source_docs(conn, ME, sid, False)
    assert docs.list_docs(conn, include_index=True) == []



@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from watson.web import routes
    path = tmp_path / "watson.db"
    real_connect = db.connect
    monkeypatch.setattr(db, "connect", lambda p=None: real_connect(path))
    monkeypatch.setattr(routes, "_sync_soon", lambda: None)
    from watson import service
    c = TestClient(service.app, base_url="http://localhost")
    conn = real_connect(path)
    projects.create_project(conn, ME, "pdfEddie", "own_product", key="PE")
    yield c, conn
    conn.close()


H = {"X-Watson": "1"}


def test_board_pages_and_editing(client):
    c, conn = client
    r = c.post("/api/docs", json={"project": "pe"}, headers=H)
    doc_id = r.json()["id"]
    assert r.json()["redirect"] == f"/docs/{doc_id}?edit=1"
    assert c.post(f"/api/docs/{doc_id}", json={"title": "Launch plan", "body": "## Steps\n\n- [ ] Ship"},
                  headers=H).status_code == 200
    sub = c.post("/api/docs", json={"parent": doc_id, "title": "Store copy"}, headers=H).json()["id"]
    for url in ["/docs", "/docs?q=launch", "/docs?project=pe&q=ship", f"/docs/{doc_id}",
                f"/docs/{doc_id}?edit=1", f"/docs/{sub}", "/docs?project=pe", "/projects/pe", "/today"]:
        assert c.get(url).status_code == 200, url
    page = c.get(f"/docs/{doc_id}").text
    assert 'id="steps"' in page and "Store copy" in page and "Launch plan" in page
    assert "data-start-editing" in c.get(f"/docs/{doc_id}?edit=1").text
    assert "<mark>launch</mark>" in c.get("/docs?q=launch").text.lower()
    assert c.post("/api/docs/preview", json={"body": "**hi**"}, headers=H).json()["html"] == "<p><strong>hi</strong></p>\n"
    assert c.get("/docs/999").status_code == 404
    r = c.post("/api/docs/search", json={"q": "laun"}, headers=H).json()
    assert [d["title"] for d in r["results"]] == ["Launch plan"] and not r["recent"]
    assert c.post("/api/docs/search", json={"q": ""}, headers=H).json()["recent"] is True
    r = c.get("/docs/p/pe", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (302, "/docs?project=pdfeddie")
    listing = c.get("/docs?project=pe").text  # the header picker is the one filter: it shows pdfEddie
    assert '<option value="pdfeddie" selected' in listing and '"project": "pdfeddie"' in listing
    assert 'name="project"' not in listing  # no second project picker

    r = c.post(f"/api/docs/{doc_id}/delete", headers=H).json()
    assert (r["undo"], r["redirect"]) == (f"/api/docs/{doc_id}/restore", "/docs?project=pdfeddie")
    assert c.get(f"/docs/{sub}").status_code == 404
    c.post(r["undo"], headers=H)
    assert c.get(f"/docs/{sub}").status_code == 200
    assert c.post("/api/docs", json={"project": "pe"}).status_code == 403  # CSRF header required


def test_source_docs_switch_on_project_page(client):
    c, conn = client
    src = projects.link_repo(conn, ME, "pe", "8apps-co/pdfEddie")
    assert "Docs off" in c.get("/projects/pe").text
    assert c.post(f"/api/sources/{src['id']}/docs", json={"on": True}, headers=H).status_code == 200
    assert projects.get_source(conn, src["id"])["config"]["docs"] is True
    assert "Docs on" in c.get("/projects/pe").text


def test_mcp_doc_tools(client):
    from watson import mcp_server
    c, conn = client
    d = mcp_server.add_doc("Release checklist", "Bump the version.", project="PE", tags=["Release"])
    assert d["link"].endswith(f"/docs/{d['id']}") and d["tags"] == ["release"] and d["editable"]
    mcp_server.update_doc(d["id"], append="Then tag it.")
    full = mcp_server.get_doc(str(d["id"]))
    assert full["body"] == "Bump the version.\n\nThen tag it.\n"
    hits = mcp_server.search_docs("tag", project="pdfEddie")
    assert [h["id"] for h in hits] == [d["id"]] and "tag" in hits[0]["snippet"].lower()
    assert [x["title"] for x in mcp_server.list_docs("PE")] == ["Release checklist"]
    with pytest.raises(ValueError):
        mcp_server.get_doc("999")
