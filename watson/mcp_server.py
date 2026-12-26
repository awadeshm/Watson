"""Watson's remote MCP server (claude.ai custom connector at watson-mcp.awade.sh/mcp).

Every tool goes through watson.core acting as me('mcp'), so ownership rules,
project-specific IDs and the activity log apply exactly as on the board.
Served by the Watson service (service.py); auth is OAuth (watson.core.oauth),
enforced in watson.web.auth before a request reaches this app.
"""
from contextlib import contextmanager
from datetime import date, timedelta

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from watson import config, db
from watson.core import WatsonError, agenda, docs, projects, reviews, tasks
from watson.model import PRIORITIES, PROJECT_TYPES, STATUSES, me
from watson.sources import meetings, sync

ME = me("mcp")
FIELD_NAMES = {"due_date": "due", "planned_date": "planned", "project_id": "project", "logged_on": "logged"}  # core -> tool args
DEFAULT_EFFORT = 1.0  # hours assumed for planning when a task has no estimate

INSTRUCTIONS = """Watson is a shared work assistant (Awadesh's, used by his team): one list of
projects and tasks collected from GitHub and GitLab repos (TASKS.md files),
meeting notes, and tasks people add by hand.

- You act as the person who connected this Claude (get_open_work returns `you`).
  Changes are recorded under their name. Projects are shared; each person's
  Inbox (tasks without a project) and meetings are private to them.

- Task IDs look like PE-12 (project key + number). Always show them.
- Dates are YYYY-MM-DD in IST; get_open_work returns today's date.
- Ownership: fields a person sets (status, priority, due, planned, notes, tags...)
  are theirs; Watson's syncs never override them.
- Tags are free labels on tasks (e.g. ios, android, web for an app); a project's
  tags in use come with get_project. Reuse existing tags rather than inventing
  near-duplicates; filter with search_tasks(tag=...).
- Watson is the source of truth; repo task files are only inputs. Never delete.
  Tasks that disappear from their repo wait in the review queue: mark done,
  keep open or archive, only after the user says which (resolve_review /
  approve_archive). Marking such a task done with update_task also clears it.
- Start with get_open_work for "what's on my plate"; use plan_day for a day plan.
- Docs: each project also has pages (a basic Notion). Pages from a repo's docs/
  folder are read-only (change the file in the repo); pages written in Watson can be
  added and edited (add_doc / update_doc). Look things up with search_docs, then
  get_doc for the full text; cite the page link. When the user asks to write
  something down, save notes or keep a decision, use add_doc (or update_doc with
  append), in the right project ("Inbox" = private to them). Work to do is a task, not a doc."""

server = MCPServer("Watson", instructions=INSTRUCTIONS, version="1.0")

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
DELETE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)


@contextmanager
def _conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def _task(t: dict, detail: bool = False) -> dict:
    out = {"id": t["ref"], "title": t["title"], "project": t["project_name"], "status": t["status_label"],
           "priority": PRIORITIES.get(t["priority"]) if t["priority"] else None,
           "due": t["due_date"], "planned": t["planned_date"], "logged": t.get("logged_on"),
           "effort_hours": t["effort_hours"],
           "overdue": t["overdue"] or None, "blocked_reason": t["blocked_reason"],
           "removed_from_source": t["removed_from_source"] or None,
           "source_url": t["source_url"], "parent": t.get("parent_ref"), "tags": t.get("tags"),
           "assignee": t.get("assignee"),
           "subtasks_done": f"{t['n_subtasks_done']}/{t['n_subtasks']}" if t.get("n_subtasks") else None}
    if detail:
        out.update(notes=t["notes"] or None, details=t["details"] or None,
                   yours=sorted(FIELD_NAMES.get(f, f) for f in t["user_fields"]) or None, auto_detected=t["auto_detected"],
                   created=t["created_at"], updated=t["updated_at"], completed=t["completed_at"])
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def _project(p: dict) -> dict:
    out = {"name": p["name"], "key": p["key"], "company": p.get("company_name"),
           "company_general": True if p.get("is_general") else None, "type": PROJECT_TYPES[p["type"]],
           "priority": PRIORITIES[p["priority"]], "status": p["status"],
           "website": p.get("url"), "repos": [s["name"] for s in p.get("sources", [])],
           "context": p["context"] or None}
    for k in ("n_todo", "n_in_progress", "n_blocked", "n_deferred", "n_overdue", "n_removed"):
        if p.get(k):
            out[k[2:]] = p[k]
    errors = [f"{s['name']}: {s['last_error']}" for s in p.get("sources", []) if s.get("last_error")]
    if errors:
        out["source_errors"] = errors
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def _review(r: dict) -> dict:
    out = {"review_id": r["id"], "kind": r["kind"], "task": r["task_ref"], "title": r["task_title"],
           "project": r["project_name"], "since": r["created_at"][:10]}
    if r["kind"] == "removed_from_source":
        out["what"] = f"No longer in {r['source_name'] or 'its source'}; done, keep open, or archive?"
        out["decisions"] = ["done", "keep", "archive"]
    elif r["kind"] == "confirm_task_files":
        out["what"] = f"{r['source_name']}: use these files for tasks?"
        out["files"] = r["payload"].get("files")
        out["decisions"] = ["confirm", "reject"]
    elif r["kind"] == "meeting_item":
        p = r["payload"]
        out.update(title=p["title"], what=f"From meeting {p.get('meeting_title')!r}: owner unclear"
                   + (f" ({p['owner_name']})" if p.get("owner_name") else "") + "; add as your task?",
                   decisions=["add", "skip"])
    elif r["kind"] == "whatsapp_item":
        p = r["payload"]
        out.update(title=p["title"], what=f"From WhatsApp {p.get('chat')!r}: owner unclear"
                   + (f" ({p['owner_name']})" if p.get("owner_name") else "") + "; add as your task?",
                   decisions=["add", "skip"])
    elif r["kind"] == "possible_duplicate":
        out["what"] = f"Possible duplicate: {r['payload'].get('reason', '')}"
        out["decisions"] = ["merge", "keep"]
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except WatsonError as e:
        raise ValueError(str(e)) from None


def _scope_ids(conn, ref: str | None):
    """A project (name, slug or key) -> its id; else a company (name or key) -> its project ids."""
    if not ref:
        return None
    try:
        return projects.get_project(conn, ref)["id"]
    except WatsonError:
        from watson.core import companies
        try:
            return companies.project_ids(conn, companies.get_company(conn, ref)["id"])
        except WatsonError:
            raise ValueError(f"No project or company {ref!r}") from None


def _in(pid, project_id) -> bool:
    return pid is None or (project_id in pid if isinstance(pid, list) else project_id == pid)


# -- read --------------------------------------------------------------------

@server.tool(annotations=READ)
def get_open_work(project: str | None = None) -> dict:
    """Everything open, most urgent first: overdue, due/planned today, in progress,
    due this week, blocked, plus the next to-dos, per-project counts, how many
    items wait in the review queue, sources that failed to sync, and calendar
    meetings of the last 7 days whose notes Watson hasn't received.
    Only the user's own work: tasks assigned to someone else (e.g. a team's rows in
    a shared sheet) are left out; use search_tasks(who="all") for those.
    Optionally limit to one project (name, slug or key like PE) or a whole company (e.g. Kreg)."""
    with _conn() as conn:
        a = agenda.agenda(conn, who="mine")
        pid = _scope_ids(conn, project)
        keep = lambda t: _in(pid, t["project_id"])  # noqa: E731
        shown = set()
        from watson.core import users
        me_email = users.acting_user()
        out = {"you": {"email": me_email, "name": users.names(conn).get(me_email, "")},
               "today": a["today"], "week_ends": a["week_end"]}
        for bucket in ("overdue", "due_today", "in_progress", "this_week", "blocked"):
            rows = [t for t in a[bucket] if keep(t) and t["id"] not in shown]
            shown.update(t["id"] for t in rows)
            out[bucket] = [_task(t) for t in rows]
        rest = [t for t in tasks.list_tasks(conn, project=pid, status="todo", who="mine") if t["id"] not in shown]
        out["next_todo"] = [_task(t) for t in rest[:15]]
        if len(rest) > 15:
            out["more_todo"] = len(rest) - 15
        out["projects"] = [_project(p) for p in projects.list_projects(conn) if _in(pid, p["id"])]
        out["review_queue"] = len(reviews.list_reviews(conn))
        out["source_errors"] = agenda.health(conn)
        tok = agenda.claude_token()
        if tok["warn"] and users.is_owner(me_email):
            out["source_errors"].append({"source": "Watson's Claude token", "error": (
                f"expires {tok['expires']}, renew it (steps in Watson Settings → General)" if tok["set"]
                else "not set, so Watson's AI may stop working (steps in Watson Settings → General)")})
        from watson.sources import calendar
        missing = calendar.missing_notes(conn)
        if missing and not pid:
            out["meeting_notes_missing"] = [{"meeting": e["title"], "when": f"{e['date']} {e['start_time']}",
                                             "calendar": e["account"]} for e in missing]
        return out


@server.tool(annotations=READ)
def list_projects(include_archived: bool = False) -> list[dict]:
    """All projects with their company, type, priority, linked repos and task counts, highest
    priority first. Company-level work (sales, admin) is in the company's general project
    (company_general: true); add such tasks there."""
    with _conn() as conn:
        return [_project(p) for p in projects.list_projects(conn, include_archived=include_archived)]


@server.tool(annotations=READ)
def list_companies() -> list[dict]:
    """Companies (e.g. Kreg, 8apps, SimplifyS): their projects, general project key (for
    company-level tasks), members with access and team (names tasks may be assigned to)."""
    from watson.core import companies, users
    with _conn() as conn:
        names = users.names(conn)
        ps = projects.list_projects(conn, include_archived=True)
        return [{"name": c["name"], "key": c["key"], "general_project": c["key"],
                 "projects": [p["name"] for p in ps if p["company_id"] == c["id"] and not p["is_general"]],
                 "members": [names.get(e, e) for e in c["members"]], "team": c["team"]}
                for c in companies.list_companies(conn)]


@server.tool(annotations=READ)
def get_project(project: str, include_done: bool = False) -> dict:
    """One project (name, slug or key) with its context, repos and tasks."""
    with _conn() as conn:
        p = _call(projects.get_project, conn, project)
        counts = next((x for x in projects.list_projects(conn, include_archived=True) if x["id"] == p["id"]), p)
        out = _project({**counts, "sources": p["sources"]})
        out["tags"] = [x["tag"] for x in tasks.tags_in_use(conn, p["id"])]
        out["tasks"] = [_task(t) for t in tasks.list_tasks(conn, project=p["id"], include_closed=include_done)
                        if include_done or t["status"] != "archived"]
        return out


@server.tool(annotations=READ)
def get_task(task: str) -> dict:
    """Full detail of one task by ID (e.g. PE-12): notes, source details, which fields
    are yours, its parent and its subtasks."""
    with _conn() as conn:
        t = _call(tasks.get_task, conn, task)
        out = _task(t, detail=True)
        if t["n_subtasks"]:
            out["subtasks"] = [_task(s) for s in tasks.list_tasks(conn, parent=t["id"], include_closed=True)
                               if s["status"] != "archived"]
        return out


@server.tool(annotations=READ)
def search_tasks(query: str = "", project: str | None = None, include_done: bool = False,
                 tag: str | None = None, who: str = "all") -> list[dict]:
    """Find tasks whose title, notes or source details contain the text, and/or
    that carry a tag (e.g. tag="ios"; query may then be empty), and/or in a project or
    company (name or key).
    who: "all" (default, anyone's) or "mine" (not assigned to someone else).
    Each task shows `assignee` when it's assigned to someone."""
    if not query.strip() and not tag and not project:
        raise ValueError("Give a query, a tag, a project or a combination")
    with _conn() as conn:
        rows = _call(tasks.list_tasks, conn, project=_scope_ids(conn, project), search=query.strip() or None, tag=tag,
                     include_closed=include_done, who="mine" if who == "mine" else None)
        return [_task(t) for t in rows[:50]]


@server.tool(annotations=DELETE)
def delete_task(task: str) -> dict:
    """Delete a task the user says isn't needed or was read wrongly from a source
    (with its subtasks). It disappears everywhere and its source won't recreate it.
    Only when the user explicitly asks to delete that task; for "done" or "drop it for
    now" use update_task (status done / deferred) instead. Confirm before deleting
    more than one task."""
    with _conn() as conn:
        t = _call(tasks.delete_task, conn, ME, task)
        return {"deleted": t["ref"], "title": t["title"]}


@server.tool(annotations=READ)
def review_queue(project: str | None = None) -> list[dict]:
    """Items waiting for the user's decision (shown in the board's Inbox): tasks removed
    from their source (mark done, keep open or archive), task files to confirm, possible
    duplicates, meeting / WhatsApp items whose owner is unclear. `project` (key, slug or
    name) narrows it to one project."""
    with _conn() as conn:
        pid = _call(projects.get_project, conn, project)["id"] if project else None
        return [_review(r) for r in reviews.list_reviews(conn, project_id=pid)]


@server.tool(annotations=READ)
def plan_day(hours: float, constraints: str = "") -> dict:
    """Suggest what to work on today within `hours`. Order: overdue, due today,
    planned for today, in progress, due this week, then the rest by project and
    task priority; blocked and deferred are left out. Tasks without an estimate
    count as 1 hour. `constraints` (e.g. "no calls", "only pdfEddie", "deep work
    first") are for you to apply when presenting the plan; adjust the suggestion
    accordingly. To commit the plan, set planned=<today> on the chosen tasks with
    update_task."""
    with _conn() as conn:
        t0 = db.today()
        week = (date.fromisoformat(t0) + timedelta(days=6)).isoformat()
        candidates = [t for t in tasks.list_tasks(conn, status=["todo", "in_progress"], who="mine")]

        def reason(t):
            if t["overdue"]:
                return 0, f"overdue (due {t['due_date']})"
            if t["due_date"] == t0:
                return 1, "due today"
            if t["planned_date"] and t["planned_date"] <= t0:
                return 2, "planned for today"
            if t["status"] == "in_progress":
                return 3, "in progress"
            if t["due_date"] and t["due_date"] <= week:
                return 4, f"due {t['due_date']}"
            return 5, "next by priority"

        ranked = sorted(candidates, key=lambda t: (reason(t)[0], *tasks.sort_key(t)))
        plan, total, later = [], 0.0, []
        for t in ranked:
            effort = t["effort_hours"] or DEFAULT_EFFORT
            item = {**_task(t), "why": reason(t)[1], "hours": effort,
                    **({"estimated": True} if not t["effort_hours"] else {})}
            if total + effort <= hours + 1e-9:
                plan.append(item)
                total += effort
            elif len(later) < 8:
                later.append(item)
        return {"today": t0, "hours_available": hours, "hours_planned": round(total, 2),
                "constraints": constraints or None, "plan": plan, "next_if_time": later,
                "blocked": [_task(t) for t in tasks.list_tasks(conn, status="blocked", who="mine")][:10]}


# -- write -------------------------------------------------------------------

@server.tool(annotations=WRITE)
def add_task(title: str, project: str | None = None, priority: str | None = None,
             due: str | None = None, planned: str | None = None, status: str = "todo",
             notes: str | None = None, effort_hours: float | None = None,
             blocked_reason: str | None = None, parent: str | None = None,
             tags: list[str] | None = None, logged: str | None = None) -> dict:
    """Add a task. parent: a task ID (e.g. PE-12) to add this as its subtask (same
    project; one level deep). project: name, slug or key (omit for Inbox). priority:
    urgent/high/medium/low. due/planned: YYYY-MM-DD. status: todo, in_progress,
    to_deploy (built, waiting to be deployed), blocked, deferred or done. tags: labels like ["ios", "web"] (reuse the project's
    existing tags). logged: YYYY-MM-DD the day it was raised (e.g. the meeting's or
    message's date; default today). Returns the new task with its ID."""
    with _conn() as conn:
        t = _call(tasks.add_task, conn, ME, title, project=project, parent=parent, priority=priority, due_date=due,
                  planned_date=planned, status=status, notes=notes, effort_hours=effort_hours,
                  blocked_reason=blocked_reason, tags=tags or None, logged_on=logged)
        return _task(t, detail=True)


@server.tool(annotations=WRITE)
def update_task(task: str, status: str | None = None, priority: str | None = None,
                due: str | None = None, planned: str | None = None, notes: str | None = None,
                append_note: str | None = None, blocked_reason: str | None = None,
                effort_hours: float | None = None, project: str | None = None,
                title: str | None = None, tags: list[str] | None = None,
                add_tags: list[str] | None = None, remove_tags: list[str] | None = None,
                parent: str | None = None, logged: str | None = None) -> dict:
    """Change a task by ID (e.g. PE-12). Only pass fields to change; pass "" to
    clear due/planned/priority/blocked_reason/logged. logged: the day it was raised. tags replaces the task's tags ([]
    clears them); add_tags / remove_tags change just those. status: todo, in_progress, to_deploy
    (built, waiting to be deployed), blocked, deferred, done or archived. append_note adds a dated line to the notes;
    notes replaces them. Moving to another project gives the task a new ID (the
    old one keeps working). parent: a task ID makes this task its subtask (a step of
    that work; it moves to that project), "" makes it top-level again.
    Fields you set become yours: syncs won't override them."""
    with _conn() as conn:
        current = _call(tasks.get_task, conn, task)
        if parent is not None:
            current = _call(tasks.set_parent, conn, ME, current["id"], parent or None)
        changes = {"status": status, "priority": priority, "due_date": due, "planned_date": planned,
                   "notes": notes, "blocked_reason": blocked_reason, "effort_hours": effort_hours,
                   "title": title, "logged_on": logged}
        changes = {k: v for k, v in changes.items() if v is not None}
        if tags is not None or add_tags or remove_tags:
            new = tasks.normalize_tags(tags) if tags is not None else list(current["tags"])
            drop = set(tasks.normalize_tags(remove_tags))
            changes["tags"] = [t for t in new + tasks.normalize_tags(add_tags) if t not in drop]
        if project is not None:
            changes["project_id"] = _call(projects.get_project, conn, project)["id"]
        if append_note:
            base = changes.get("notes", current["notes"] or "")
            changes["notes"] = (base + "\n" if base else "") + f"{db.today()}: {append_note.strip()}"
        if not changes and parent is None:
            raise ValueError("Nothing to change")
        applied = _call(tasks.update_task, conn, ME, current["id"], **changes) if changes else {}
        if parent is not None:
            applied = {**applied, "parent": True}
        t = tasks.get_task(conn, current["id"])
        return {"task": _task(t, detail=True), "changed": sorted(applied) or "nothing (already set)"}


@server.tool(annotations=WRITE)
def onboard_project(name: str, type: str, priority: str = "medium", repos: list[str] | None = None,
                    context: str = "", key: str | None = None, website: str | None = None) -> dict:
    """Start tracking a project. type: client, paying, own_product or personal.
    priority: urgent/high/medium/low. repos: GitHub "owner/repo" or full GitHub/GitLab URLs; Watson
    mirrors them and reads TASKS.md (or finds task files with AI and queues them
    for confirmation). context: deliverables and promised timelines. key: task ID
    prefix, 2-6 letters/digits starting with a letter. Pick a short, memorable
    one yourself (usually the initials, e.g. "emailEddie" -> EE), distinct from
    the keys list_projects shows; don't ask the user. Omitted, Watson derives one.
    website: the product's site if known; otherwise Watson looks for it in the
    repos and fetches its logo for the board."""
    with _conn() as conn:
        p = _call(projects.create_project, conn, ME, name, type, priority, context, repos or [], key=key,
                  url=website)
    if repos:
        from watson import service
        service.request_sync()
    return {**_project(p), "note": "Repos sync in the background; tasks appear within a minute or two."
            if repos else "No repos linked; add tasks with add_task."}


@server.tool(annotations=WRITE)
def set_project_priority(project: str, priority: str, type: str | None = None) -> dict:
    """Change a project's priority (urgent/high/medium/low) and optionally its
    type (client, paying, own_product, personal)."""
    with _conn() as conn:
        changes = {"priority": priority, **({"type": type} if type else {})}
        return _project(_call(projects.update_project, conn, ME, project, **changes))


@server.tool(annotations=WRITE)
def update_project(project: str, name: str | None = None, website: str | None = None,
                   context: str | None = None, type: str | None = None, priority: str | None = None,
                   status: str | None = None, key: str | None = None, add_repo: str | None = None) -> dict:
    """Change a project's details: name, website (its logo is fetched for the
    board; "" clears it), context (deliverables, promised timelines), type,
    priority, status (active/paused/archived), key (task IDs are renumbered; old
    IDs keep working) or link another repo (GitHub owner/repo or GitHub/GitLab URL)."""
    with _conn() as conn:
        changes = {k: v for k, v in {"name": name, "url": website, "context": context, "type": type,
                                     "priority": priority, "status": status, "key": key}.items()
                   if v is not None}
        p = _call(projects.get_project, conn, project)
        if changes:
            p = _call(projects.update_project, conn, ME, p["id"], **changes)
        if add_repo:
            _call(projects.link_repo, conn, ME, p["id"], add_repo)
            p = projects.get_project(conn, p["id"])
    if add_repo or website:
        from watson import service
        service.request_sync()
    return _project(p)


@server.tool(annotations=WRITE)
def approve_archive(task: str) -> dict:
    """Archive a task that is waiting in the review queue because it disappeared
    from its source. Only call this after the user has said to archive it."""
    with _conn() as conn:
        _call(reviews.approve_archive, conn, ME, task)
        return _task(tasks.get_task(conn, task))


@server.tool(annotations=WRITE)
def resolve_review(review_id: int, decision: str, project: str | None = None) -> dict:
    """Decide a review-queue item (see review_queue for its allowed decisions):
    removed from source: done / keep / archive; task files: confirm / reject;
    possible duplicate: merge / keep; meeting / WhatsApp item with unclear owner: add / skip
    (`project` = add it to that project instead of the proposed one).
    Only on the user's say-so."""
    with _conn() as conn:
        r = _call(reviews.resolve, conn, ME, review_id, decision, project)
        return {"review_id": review_id, "resolution": r["resolution"]}


@server.tool(annotations=WRITE)
def sync_now(project: str | None = None) -> list[dict]:
    """Check sources for changes right now (all, or one project's repos) and
    return what changed. Usually takes seconds; may take a few minutes if a repo
    needs AI to read new tasks."""
    with _conn() as conn:
        if project:
            results = sync.sync_project(conn, _call(projects.get_project, conn, project)["id"])
        else:
            results = sync.sync_all(conn, trigger="on_demand")
        return [{k: r.get(k) for k in ("source", "status", "summary", "error") if r.get(k)} for r in results]


# -- meetings ------------------------------------------------------------------

def _meeting(m: dict, detail: bool = False) -> dict:
    out = {"meeting_id": m["id"], "title": m["title"], "date": m["date"], "time": m["start_time"],
           "attendees": m["attendees"] or None, "summary": m["summary"] or None,
           "sources": m.get("channels") or None, "tasks": m.get("n_tasks")}
    if detail:
        out["minutes"] = m.get("minutes") or ("being written; ask again in a minute or two"
                                              if m.get("minutes_status") == "pending" else None)
        out["tasks"] = [_task(t) for t in m["tasks"]]
        out["notes"] = [{"channel": n["channel"], "status": n["status"], "received": n["received_at"][:16],
                         "for_others": [f"{i['title']} ({i.get('owner_name') or 'someone else'})"
                                        for i in n["result"].get("items", []) if i.get("owner") == "other"]
                         or None} for n in m["notes"]]
    return {k: v for k, v in out.items() if v not in (None, "", [])}


@server.tool(annotations=WRITE)
def add_meeting_notes(notes: str, title: str = "", meeting_time: str | None = None,
                      channel: str = "manual", external_id: str | None = None) -> dict:
    """Send meeting notes to Watson. Use this whenever the user pastes or shares
    meeting notes, minutes, a summary or a transcript (Gemini notes, Claude
    Meetings, an email from a participant...) and wants them in Watson, or asks
    to "send this to Watson". Pass the FULL text exactly as given, not your own
    summary. Watson works out which meeting it is (several copies of the same
    call are merged), creates tasks for the user's action items in the right
    project (else Inbox), skips items owned by others, queues unclear-owner
    items for review, and dedups against existing tasks. Then tell the user what
    was created, what was skipped and what needs his decision.
    title: the meeting's name if known. meeting_time: ISO date/time if known.
    channel: manual (pasted, default), claude (from Claude Meetings), gemini, email.
    external_id: the source's own id (e.g. a Claude meeting id) so re-sending is a no-op."""
    with _conn() as conn:
        note = _call(meetings.ingest, conn, channel, notes, title=title, started_at=meeting_time,
                     external_id=external_id)
        if note["duplicate"]:
            if note["meeting_id"]:
                return {"already_received": True, **_meeting(meetings.get_meeting(conn, note["meeting_id"]), True)}
            return {"already_received": True, "status": note["status"]}
        r = meetings.process_note(conn, note["id"], trigger="mcp")
        if r["status"] != "done":
            return {"status": r["status"], "error": r.get("error")}
        return {"result": r["summary"], **_meeting(meetings.get_meeting(conn, r["meeting_id"]), True)}


@server.tool(annotations=READ)
def new_meeting_ids(external_ids: list[str], channel: str = "claude") -> list[str]:
    """Which of these meeting ids Watson hasn't received yet (from this channel,
    for this person). Use before add_meeting_notes in a routine that forwards
    meetings (e.g. Claude Meetings ids), so only new meetings are fetched and sent."""
    with _conn() as conn:
        seen = meetings.received(conn, channel, external_ids)
        return [i for i in external_ids if i and i not in seen]


@server.tool(annotations=READ)
def list_meetings(limit: int = 20) -> list[dict]:
    """Recent meetings Watson has notes for, newest first, with how many tasks each produced."""
    with _conn() as conn:
        return [_meeting(m) for m in meetings.list_meetings(conn, limit)]


@server.tool(annotations=READ)
def get_meeting(meeting_id: int) -> dict:
    """One meeting: summary, attendees, which notes were received, the tasks it
    produced (or matched), the items that were for other people, and `minutes`:
    the shareable minutes of meeting (MoM), plain text ready to email. When the
    user wants to send or share the MoM, use the minutes as written (adjust only
    what they ask) and draft the email for them to send; never send it yourself."""
    with _conn() as conn:
        return _meeting(_call(meetings.get_meeting, conn, meeting_id), detail=True)


# -- docs --------------------------------------------------------------------

def _doc(d: dict, body: bool = False) -> dict:
    out = {"id": d["id"], "title": d["title"], "project": "Private (Inbox)" if d.get("project_owner") else d["project_name"],
           "link": f"{config.BOARD_URL}/docs/{d['id']}", "editable": d["editable"]}
    if not d["editable"]:
        out.update(repo=d["source_name"], path=d["path"], file=d["url"])
    for k in ("type", "summary", "status", "updated_on"):
        if d.get(k) and not (k == "status" and d[k] == "current"):
            out[k] = d[k]
    if d.get("tags"):
        out["tags"] = d["tags"]
    if d.get("snippet"):
        out["snippet"] = d["snippet"].replace("[[", "").replace("]]", "")
    if body:
        out["body"] = d["body"]
        if d.get("parents"):
            out["parents"] = [p["title"] for p in d["parents"]]
        if d.get("children"):
            out["subpages"] = [{"id": c["id"], "title": c["title"]} for c in d["children"]]
    return out


@server.tool(annotations=READ)
def search_docs(query: str, project: str | None = None) -> list[dict]:
    """Search docs (pages per project: repo docs/ folders and pages written in Watson)
    by words in the title, summary, tags or text; prefixes count ("depl" finds deploy).
    Optionally within a project or company (name or key). Best matches first, each
    with a snippet; use get_doc for the full page."""
    with _conn() as conn:
        return [_doc(d) for d in docs.search(conn, query, project=_scope_ids(conn, project), limit=20)]


@server.tool(annotations=READ)
def list_docs(project: str) -> list[dict]:
    """Every page of a project or company (name or key): title, type, summary, repo path
    for repo pages. No page text; use get_doc for that."""
    with _conn() as conn:
        return [_doc(d) for d in docs.list_docs(conn, _scope_ids(conn, project))]


@server.tool(annotations=READ)
def get_doc(doc: str) -> dict:
    """One page by id (e.g. "12") or its Watson link: full Markdown text, type, tags,
    where it comes from (repo file, or written in Watson: `editable`), its parent pages
    and subpages."""
    with _conn() as conn:
        return _doc(_call(docs.get_doc, conn, doc), body=True)


@server.tool(annotations=WRITE)
def add_doc(title: str, body: str = "", project: str | None = None, parent: str | None = None,
            tags: list[str] | None = None) -> dict:
    """Write a new page in Watson (Markdown). project: name or key ("Inbox" or none =
    private to the user); parent: a page id to nest it under (it then lives in that
    page's project). Returns the page with its link."""
    with _conn() as conn:
        return _doc(_call(docs.create_doc, conn, ME, project, title, body, parent=parent, tags=tags))


@server.tool(annotations=WRITE)
def update_doc(doc: str, title: str | None = None, body: str | None = None, append: str | None = None,
               tags: list[str] | None = None, status: str | None = None, project: str | None = None) -> dict:
    """Change a page written in Watson (repo pages are read-only: say which file to
    change instead). body replaces the whole text; append adds a paragraph at the end
    (prefer it for adding notes). status: current, draft or outdated. project: move the
    page (and its subpages) to another project."""
    with _conn() as conn:
        return _doc(_call(docs.update_doc, conn, ME, doc, title=title, body=body, append=append, tags=tags,
                          status=status, project=project))


def http_app():
    """The streamable-HTTP app; service.py adds its /mcp route and runs its session manager.
    Host checks are done by watson.web.auth, so the SDK's localhost-only default is off."""
    return server.streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
