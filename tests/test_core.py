import pytest

from watson import db
from watson.core import WatsonError, activity, projects, reviews, tasks
from watson.model import me, watson
from watson.sources import tasksmd

ME = me("test")
W = watson("git")


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "watson.db")
    yield c
    c.close()


@pytest.fixture
def project(conn):
    return projects.create_project(conn, ME, "pdfEddie", "product", "medium", key="pe",
                                   repos=["https://github.com/8apps-co/pdfEddie"])


def _source_task(conn, project, **fields):
    src = project["sources"][0]
    return tasks.create_source_task(conn, W, title="Ship 1.2.1", project_id=project["id"],
                                    source_id=src["id"], source_url="https://x", **fields)


def test_project_onboarding(conn, project):
    assert project["type"] == "own_product"
    assert project["sources"][0]["locator"] == "github.com/8apps-co/pdfEddie"
    assert projects.get_project(conn, "PDFEDDIE")["id"] == project["id"]
    with pytest.raises(WatsonError):
        projects.create_project(conn, ME, "pdfeddie", "client")
    projects.update_project(conn, ME, "pdfeddie", priority="high", type="client")
    assert projects.get_project(conn, "pdfeddie")["priority"] == "high"


def test_watson_follows_source_until_i_set_a_field(conn, project):
    t = _source_task(conn, project, status="todo", priority="medium")
    assert t["auto_detected"] and t["user_fields"] == []
    tasks.update_task(conn, W, t["id"], status="blocked", priority="high", title="Ship 1.2.1 (9)")
    t = tasks.get_task(conn, t["id"])
    assert (t["status"], t["priority"], t["title"]) == ("blocked", "high", "Ship 1.2.1 (9)")

    tasks.update_task(conn, ME, t["id"], priority="low", status="in_progress", notes="mine")
    assert set(tasks.get_task(conn, t["id"])["user_fields"]) == {"priority", "status", "notes"}

    # Watson can't override my priority, notes, or move my status backwards/sideways...
    assert tasks.update_task(conn, W, t["id"], priority="urgent", status="todo") == {}
    assert tasks.update_task(conn, W, t["id"], status="blocked") == {}
    # ...but may move it forward on source evidence, and still owns the title.
    applied = tasks.update_task(conn, W, t["id"], status="done", title="Ship it")
    t = tasks.get_task(conn, t["id"])
    assert set(applied) == {"status", "title"}
    assert (t["status"], t["priority"], t["notes"]) == ("done", "low", "mine")
    assert t["completed_at"]


def test_watson_never_archives_or_unarchives(conn, project):
    t = _source_task(conn, project)
    assert tasks.update_task(conn, W, t["id"], status="archived") == {}
    tasks.update_task(conn, ME, t["id"], status="archived")
    assert tasks.update_task(conn, W, t["id"], status="done") == {}
    assert tasks.update_task(conn, W, t["id"], notes="x", planned_date="2026-12-01") == {}


def test_removed_from_source_goes_to_review(conn, project):
    t = _source_task(conn, project)
    tasks.mark_removed_from_source(conn, W, t["id"])
    tasks.mark_removed_from_source(conn, W, t["id"])  # idempotent
    queue = reviews.list_reviews(conn)
    assert len(queue) == 1 and queue[0]["task_ref"] == t["ref"]

    tasks.mark_back_in_source(conn, W, t["id"])
    assert reviews.list_reviews(conn) == []

    tasks.mark_removed_from_source(conn, W, t["id"])
    reviews.approve_archive(conn, ME, t["ref"])
    assert tasks.get_task(conn, t["id"])["status"] == "archived"
    assert reviews.list_reviews(conn) == []


def test_keep_leaves_task_open(conn, project):
    t = _source_task(conn, project)
    tasks.mark_removed_from_source(conn, W, t["id"])
    reviews.resolve(conn, ME, reviews.list_reviews(conn)[0]["id"], "keep")
    t = tasks.get_task(conn, t["id"])
    assert t["status"] == "todo" and t["removed_from_source"]


def test_manual_task_and_activity_log(conn, project):
    t = tasks.add_task(conn, ME, "Call the accountant", project="pdfeddie",
                       priority="High", due_date="2026-11-01", status="To do")
    assert t["ref"] == "PE-1" and not t["auto_detected"]
    assert set(t["user_fields"]) == {"priority", "due_date", "status", "project_id"}
    assert t["overdue"]
    with pytest.raises(WatsonError):
        tasks.update_task(conn, ME, t["ref"], due_date="next week")
    log = activity.recent(conn, "task", t["id"])
    assert log[0]["actor"] == "me" and log[0]["action"] == "create"


def test_list_sorting_and_filters(conn, project):
    other = projects.create_project(conn, ME, "Curate", "client", "urgent")
    tasks.add_task(conn, ME, "low prio", project="pdfeddie", priority="low")
    tasks.add_task(conn, ME, "urgent project", project=other["id"])
    done = tasks.add_task(conn, ME, "finished", project="pdfeddie", status="done")
    titles = [t["title"] for t in tasks.list_tasks(conn)]
    assert titles == ["urgent project", "low prio"]
    assert done["id"] in [t["id"] for t in tasks.list_tasks(conn, include_closed=True)]
    assert [t["title"] for t in tasks.list_tasks(conn, project="curate")] == ["urgent project"]


def test_project_specific_ids(conn, project):
    curate = projects.create_project(conn, ME, "Curate App", "client")
    assert curate["key"] == "CA"
    a = tasks.add_task(conn, ME, "a", project="pe")
    b = tasks.add_task(conn, ME, "b", project="pe")
    c = tasks.add_task(conn, ME, "c", project="CA")
    assert (a["ref"], b["ref"], c["ref"]) == ("PE-1", "PE-2", "CA-1")
    assert tasks.get_task(conn, "pe-2")["id"] == b["id"]

    # Moving a task: next number in the new project; the old ID still resolves.
    tasks.update_task(conn, ME, "PE-2", project_id="curate-app")
    assert tasks.get_task(conn, "PE-2")["ref"] == "CA-2"
    assert tasks.add_task(conn, ME, "d", project="pe")["ref"] == "PE-3"  # never reused

    # Renaming a key: old IDs keep working.
    projects.update_project(conn, ME, "pdfeddie", key="EDDIE")
    assert tasks.get_task(conn, "PE-1")["ref"] == "EDDIE-1"
    with pytest.raises(WatsonError):
        projects.update_project(conn, ME, "pdfeddie", key="CA")

    # No project -> Inbox (IN).
    assert tasks.add_task(conn, ME, "loose end")["ref"] == "IN-1"
    with pytest.raises(WatsonError):
        tasks.get_task(conn, "PE-99")


def test_derive_key(conn):
    from watson.core.projects import derive_key
    assert derive_key(conn, "emailEddie") == "EE"
    assert derive_key(conn, "Workspace AddOns") == "WAO"
    assert derive_key(conn, "8apps Tools") == "AT"
    projects.create_project(conn, me("t"), "emailEddie", "own_product")
    assert derive_key(conn, "Easy Edit") == "EA"  # EE taken -> another letter variant, not EE2


def test_project_url_ownership(conn):
    p = projects.create_project(conn, me("t"), "SaaS Insights", "client", url="saasinsights.com")
    assert p["url"] == "https://saasinsights.com" and p["url_source"] == "me"
    # Watson never replaces a URL I set
    p = projects.update_project(conn, watson("meta"), p["id"], url="https://other.example.com")
    assert p["url"] == "https://saasinsights.com"
    projects.set_meta(conn, p["id"], icon="si-0123abcd.png")
    p = projects.update_project(conn, me("board"), p["id"], url="www.saasinsights.com/")
    assert p["url"] == "https://www.saasinsights.com" and p["icon"] is None  # logo refetched for the new site
    with pytest.raises(WatsonError):
        projects.update_project(conn, me("board"), p["id"], url="not a url")


def test_removed_task_mark_done_and_auto_clear(conn):
    p = projects.create_project(conn, me("t"), "pdfEddie", "own_product", key="PE")
    src = projects.link_repo(conn, me("t"), "pe", "8apps-co/pdfEddie")["id"]
    a, b, c = (tasks.create_source_task(conn, watson("git"), title=t, project_id=p["id"], source_id=src,
                                        source_url=None, **kw)
               for t, kw in (("A", {}), ("B", {}), ("C", {"status": "done"})))
    for t in (a, b, c):
        tasks.mark_removed_from_source(conn, watson("git"), t["id"])
    open_ = {r["task_id"]: r for r in reviews.list_reviews(conn)}
    assert set(open_) == {a["id"], b["id"]}  # C was already done: flagged, not asked
    reviews.resolve(conn, me("board"), open_[a["id"]]["id"], "done")
    assert tasks.get_task(conn, a["id"])["status"] == "done"
    tasks.update_task(conn, me("mcp"), b["id"], status="done")  # closing it myself clears the review
    assert reviews.list_reviews(conn) == []
    assert tasks.get_task(conn, c["id"])["removed_from_source"]


def test_auto_archive_after_a_week(conn):
    p = projects.create_project(conn, me("t"), "pdfEddie", "own_product", key="PE")
    old = tasks.add_task(conn, me("t"), "Old", project=p["id"], status="done")
    new = tasks.add_task(conn, me("t"), "New", project=p["id"], status="done")
    open_ = tasks.add_task(conn, me("t"), "Open", project=p["id"])
    conn.execute("UPDATE tasks SET completed_at = '2020-01-01T00:00:00Z' WHERE id = ?", (old["id"],))
    assert tasks.auto_archive(conn, 7) == ["PE-1"]
    assert [tasks.get_task(conn, t["id"])["status"] for t in (old, new, open_)] == ["archived", "done", "todo"]
    assert tasks.auto_archive(conn, 0) == []


def test_done_date_from_task_file():
    items = tasksmd.parse_file("TASKS.md", "## Done\n- [x] Shipped · done: 2026-06-22\n- [x] Other\n")
    assert [i.done_date for i in items] == ["2026-06-22", None]


def test_subtasks(conn, project):
    from watson.core import WatsonError
    pdf_key = lambda _c: "PE"
    projects.create_project(conn, me("t"), "Other", "client", key="OT")
    parent = tasks.add_task(conn, me("board"), "Launch site", project=pdf_key(conn))
    s1 = tasks.add_task(conn, me("board"), "Write copy", parent=parent["ref"])
    s2 = tasks.add_task(conn, me("board"), "Pick fonts", parent=parent["ref"], project="OT")  # parent's project wins
    assert s1["parent_ref"] == parent["ref"] and s2["project_id"] == parent["project_id"]
    with pytest.raises(WatsonError):  # one level deep
        tasks.add_task(conn, me("board"), "Too deep", parent=s1["ref"])
    tasks.update_task(conn, me("board"), s1["ref"], status="done")
    p = tasks.get_task(conn, parent["ref"])
    assert (p["n_subtasks"], p["n_subtasks_done"]) == (2, 1)
    assert parent["id"] in {t["id"] for t in tasks.list_tasks(conn, top_level=True)}
    assert s2["id"] not in {t["id"] for t in tasks.list_tasks(conn, top_level=True)}
    # Moving the parent takes its subtasks along (new IDs, still its subtasks)
    tasks.update_task(conn, me("board"), parent["ref"], project_id="OT")
    kids = tasks.list_tasks(conn, parent=parent["id"], include_closed=True)
    assert {k["ref"][:2] for k in kids} == {"OT"} and all(k["parent_id"] == parent["id"] for k in kids)
    # Moving a subtask on its own makes it a top-level task there
    tasks.update_task(conn, me("board"), kids[0]["ref"], project_id=pdf_key(conn))
    assert tasks.get_task(conn, kids[0]["id"])["parent_id"] is None


def test_tags(conn, project):
    item = tasksmd.parse_file("TASKS.md", "## To do\n- [ ] Dark mode · priority: high · tags: iOS, Android\n")[0]
    assert item.tags == ["iOS", "Android"]
    assert tasksmd.parse_file("TASKS.md", "## To do\n- [ ] Plain\n")[0].tags == []
    assert tasks.normalize_tags("iOS, #Android, web app") == ["ios", "android", "web-app"]
    assert tasks.normalize_tags("ios web ios") == ["ios", "web"]
    # the source sets tags until I set them; then they're mine
    t = _source_task(conn, project, tags=item.tags)
    assert t["tags"] == ["ios", "android"] and "tags" not in t["user_fields"]
    assert tasks.update_task(conn, W, t["id"], tags=["ios"])
    tasks.update_task(conn, ME, t["id"], tags="ios, web")
    assert tasks.update_task(conn, W, t["id"], tags=["android"]) == {}
    t = tasks.get_task(conn, t["id"])
    assert t["tags"] == ["ios", "web"] and "tags" in t["user_fields"]
    tasks.add_task(conn, ME, "Web export", project="pe", tags=["web"])
    assert [x["title"] for x in tasks.list_tasks(conn, tag="#WEB")] == ["Ship 1.2.1", "Web export"]
    assert tasks.tags_in_use(conn, "pe") == [{"tag": "web", "n": 2}, {"tag": "ios", "n": 1}]
    assert activity.recent(conn, "task", t["id"])[0]["changes"]["tags"] == [["ios"], ["ios", "web"]]


def test_merge_tasks_moves_links_and_archives_the_duplicate(conn, project):
    keep = tasks.add_task(conn, ME, "Chase Perse for access", project=project["id"])
    dup = _source_task(conn, project)
    src = project["sources"][0]
    conn.execute("INSERT INTO task_links (task_id, source_id, ref, source_title, fingerprint, first_seen_at,"
                 " last_seen_at) VALUES (?,?,?,?,?,?,?)", (dup["id"], src["id"], "TASKS.md", "Ship 1.2.1", "fp",
                                                         "x", "x"))
    rid = reviews.open_review(conn, "possible_duplicate", task_id=dup["id"], source_id=src["id"],
                              payload={"other_task_id": keep["id"], "reason": "same"})
    tasks.merge_tasks(conn, ME, keep["ref"], dup["ref"])
    assert tasks.get_task(conn, dup["id"])["status"] == "archived"
    assert conn.execute("SELECT task_id FROM task_links WHERE source_id = ?", (src["id"],)).fetchone()[0] == keep["id"]
    assert reviews.get_review(conn, rid)["status"] == "resolved"
    with pytest.raises(WatsonError):
        tasks.merge_tasks(conn, ME, keep["ref"], keep["ref"])


def test_set_parent_files_a_task_as_a_step(conn, project):
    goal = tasks.add_task(conn, ME, "Set up tunnel box", project=project["id"])
    step = tasks.add_task(conn, ME, "Send Vasu the instance ID")  # Inbox: moves to the goal's project
    sub = tasks.add_task(conn, ME, "Find the ID", parent=step["ref"])
    step = tasks.set_parent(conn, ME, step["ref"], goal["ref"])
    assert (step["parent_id"], step["project_id"]) == (goal["id"], goal["project_id"])
    assert tasks.get_task(conn, sub["id"])["parent_id"] == goal["id"]  # one level deep
    assert tasks.set_parent(conn, ME, step["id"], None)["parent_id"] is None
    with pytest.raises(WatsonError):
        tasks.set_parent(conn, ME, goal["id"], goal["id"])


def test_tag_counts_can_cover_open_tasks_only(conn, project):
    tasks.add_task(conn, ME, "Open one", project=project["id"], tags="billing, app")
    tasks.add_task(conn, ME, "Closed one", project=project["id"], tags="billing, web", status="done")
    assert {t["tag"]: t["n"] for t in tasks.tags_in_use(conn)} == {"billing": 2, "app": 1, "web": 1}
    assert {t["tag"]: t["n"] for t in tasks.tags_in_use(conn, open_only=True)} == {"billing": 1, "app": 1}


def test_every_task_gets_a_logged_date_that_i_can_change(conn, project):
    from watson.db import today
    t = tasks.add_task(conn, ME, "Plain", project=project["id"])
    assert t["logged_on"] == today()
    t = tasks.add_task(conn, ME, "From a call", project=project["id"], logged_on="2026-11-30")
    assert t["logged_on"] == "2026-11-30"
    tasks.update_task(conn, ME, t["id"], logged_on="")
    assert tasks.get_task(conn, t["id"])["logged_on"] is None  # optional: clearing it is fine


def test_undo_delete_brings_back_the_task_its_subtasks_and_reviews(conn, project):
    t = tasks.add_task(conn, me("board"), "Parent", project="pe")
    sub = tasks.add_task(conn, me("board"), "Step", parent=t["ref"])
    earlier = tasks.add_task(conn, me("board"), "Old step", parent=t["ref"])
    tasks.delete_task(conn, me("board"), earlier["ref"])
    conn.execute("UPDATE tasks SET deleted_at = '2026-01-01T00:00:00Z' WHERE id = ?", (earlier["id"],))
    rid = reviews.open_review(conn, "removed_from_source", task_id=t["id"])
    tasks.delete_task(conn, me("board"), t["ref"])
    with pytest.raises(WatsonError):
        tasks.get_task(conn, t["ref"])
    with pytest.raises(WatsonError):
        tasks.restore_task(conn, watson("git"), t["ref"])
    back = tasks.restore_task(conn, me("board"), t["ref"])
    assert back["ref"] == t["ref"]
    assert tasks.get_task(conn, sub["ref"])
    with pytest.raises(WatsonError):  # deleted on its own earlier: stays deleted
        tasks.get_task(conn, earlier["ref"])
    assert reviews.get_review(conn, rid)["status"] == "open"
    with pytest.raises(WatsonError):
        tasks.restore_task(conn, me("board"), t["ref"])


def test_to_deploy_status(conn, project):
    t = tasks.add_task(conn, me("board"), "Ship the fix", project="pe")
    tasks.update_task(conn, me("board"), t["ref"], status="ready to deploy")
    assert tasks.get_task(conn, t["ref"])["status"] == "to_deploy"
    assert tasks.watson_may_set(tasks.get_task(conn, t["ref"]), "status", "done")
    assert not tasks.watson_may_set(tasks.get_task(conn, t["ref"]), "status", "in_progress")
    items = tasksmd.parse_file("TASKS.md", "## To deploy\n- [ ] Ship the fix\n")
    assert items[0].status == "to_deploy"
