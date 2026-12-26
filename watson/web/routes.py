"""Board web app: server-rendered pages + a small JSON API for edits.

Every write goes through watson.core as me('board'). Writes are JSON POSTs
that must carry the X-Watson header (a CSRF guard: cross-site forms can't set it).
Access control (Cloudflare Access JWT) is applied in watson.web.auth.
"""
import re
import sqlite3
from collections import Counter
import threading
from urllib.parse import quote
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from watson import config, db
from watson.core import WatsonError, activity, agenda, projects, reviews, runs, tasks
from watson.model import OPEN_STATUSES, PRIORITIES, PRIORITY_RANK, PROJECT_TYPES, STATUSES, me

ME = me("board")
HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals.update(STATUSES=STATUSES, PRIORITIES=PRIORITIES, PROJECT_TYPES=PROJECT_TYPES,
                             OPEN_STATUSES=OPEN_STATUSES)

router = APIRouter()


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def _relative_day(value: str | None) -> str:
    if not value:
        return ""
    d, t = date.fromisoformat(value), date.fromisoformat(db.today())
    delta = (d - t).days
    if delta == 0:
        return "today"
    if delta == 1:
        return "tomorrow"
    if delta == -1:
        return "yesterday"
    if 1 < delta < 7:
        return d.strftime("%a")
    return d.strftime("%-d %b")


def _ist_date(ts: str | None) -> str:
    """UTC timestamp -> IST date (YYYY-MM-DD)."""
    if not ts:
        return ""
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(config.TZ).date().isoformat()


templates.env.filters["relday"] = _relative_day
templates.env.filters["ist_date"] = _ist_date
def _qs(filters: dict, **over) -> str:
    """Query string for the tasks view: the current filters with some changed ('' drops one)."""
    from urllib.parse import urlencode
    q = {k: v for k, v in {**filters, **over}.items() if v}
    return "?" + urlencode(q) if q else ""


templates.env.globals["qs"] = _qs
templates.env.filters["ago"] = lambda ts: (ts or "")[:16].replace("T", " ") + (" UTC" if ts else "")


SCOPE_COOKIE = "watson_project"


def _scope(request: Request, conn: sqlite3.Connection) -> dict | None:
    """The project picked in the header (?project=slug, else remembered in a cookie);
    None = all projects. Today, Board and List show only that project."""
    ref = request.query_params.get("project")
    if ref is None:
        ref = request.cookies.get(SCOPE_COOKIE, "")
    if not ref:
        return None
    try:
        if ref.startswith("@"):  # a whole company: all its projects
            from watson.core import companies
            c = companies.get_company(conn, ref)
            general = projects.get_project(conn, c["general_project_id"])
            return {"company": c, "id": companies.project_ids(conn, c["id"]), "slug": "@" + c["slug"],
                    "name": c["name"], "key": c["key"], "icon": general["icon"], "link": f"/projects#{c['slug']}",
                    "new_slug": general["slug"]}
        return projects.get_project(conn, ref)
    except WatsonError:
        return None  # gone, or not visible to me


def _in_scope(scope, project_id) -> bool:
    if not scope:
        return True
    return project_id in scope["id"] if scope.get("company") else project_id == scope["id"]


WHO_COOKIE = "watson_who"


def _who(request: Request) -> str:
    """'mine' (default: tasks not assigned to someone else) or 'all'; ?who= sets it, a cookie remembers it."""
    w = request.query_params.get("who") or request.cookies.get(WHO_COOKIE) or "mine"
    return w if w in ("mine", "all") else "mine"


def page(request: Request, conn: sqlite3.Connection, name: str, **ctx) -> HTMLResponse:
    from watson.core import users
    viewer = users.acting_user()
    names = users.names(conn)
    ctx.update(viewer=viewer, viewer_name=names.get(viewer, ""), user_names=names, owner_email=users.owner_email(),
               is_owner=users.is_owner(viewer) or not viewer)
    from watson.core import inbox
    ctx.update(inbox_count=inbox.count(conn))
    scope = _scope(request, conn)
    from watson.core import companies
    ctx.update(scope=scope, scope_projects=projects.list_projects(conn), scope_companies=companies.list_companies(conn),
               scoped=name in ("today", "tasks", "inbox", "docs"))
    ctx.update(claude_token=agenda.claude_token() if ctx["is_owner"] else None,
               who=_who(request), who_switch=name in ("today", "tasks", "project"))
    ctx.update(request=request, health=agenda.health(conn),
               review_count=len(reviews.list_reviews(conn)), active=ctx.get("active", name))
    response = templates.TemplateResponse(request, f"{name}.html", ctx)
    if "who" in request.query_params:
        response.set_cookie(WHO_COOKIE, _who(request), max_age=365 * 86400, httponly=True, samesite="lax",
                            secure="cf-ray" in request.headers)
    if "project" in request.query_params:  # remember the pick across pages (a year; "" clears it)
        slug = scope["slug"] if scope else ""
        if slug:
            response.set_cookie(SCOPE_COOKIE, slug, max_age=365 * 86400, httponly=True, samesite="lax",
                                secure="cf-ray" in request.headers)
        else:
            response.delete_cookie(SCOPE_COOKIE)
    return response


# -- pages -------------------------------------------------------------------

@router.get("/")
def home():
    return RedirectResponse("/today", status_code=302)


@router.get("/today", response_class=HTMLResponse)
def today_page(request: Request, conn=Depends(get_conn)):
    from watson.sources import calendar
    scope = _scope(request, conn)
    return page(request, conn, "today", agenda=agenda.agenda(conn, project_id=scope["id"] if scope else None,
                                                            who=_who(request)),
                missing_notes=[] if scope else calendar.missing_notes(conn))


def _tag_pills(rows: list[dict], shown, current: str | None, closed_view: bool) -> list[dict]:
    """Tags of the tasks the other filters leave (status, priority, origin, search, project,
    Mine / All), each counting the open tasks picking it would show (closed ones only on a
    closed view, like the header count), most used first; the selected tag stays visible
    even with none, so it can be cleared."""
    from collections import Counter

    def counted(t):
        return closed_view or t["status"] not in ("done", "archived")
    n = Counter(g for t in rows for g in t["tags"])
    pills = [{"tag": g, "n": sum(map(counted, shown([t for t in rows if g in t["tags"]])))} for g in n]
    pills = sorted((p for p in pills if p["n"]), key=lambda p: (-p["n"], p["tag"]))
    if current and all(p["tag"] != current for p in pills):
        pills.append({"tag": current, "n": 0})
    return pills


ORIGINS = {"manual": "Added by hand", "git": "GitHub / GitLab", "sheet": "Google Sheets",
           "whatsapp": "WhatsApp", "meeting": "Meetings", "email": "Email"}


def origin(t: dict) -> str:
    """Where a task comes from (its primary source): a key of ORIGINS."""
    kind = t.get("source_kind")
    if not kind:
        return "manual"
    return {"gsheet": "sheet", "google": "email"}.get(kind, kind)


@router.get("/inbox", response_class=HTMLResponse)
def inbox_page(request: Request, conn=Depends(get_conn)):
    """My Inbox: tasks without a project, and everything waiting for my decision (reviews),
    filtered by the header's project; pills show how many decisions each project has."""
    from collections import Counter
    from watson.core import inbox
    scope = _scope(request, conn)
    items = reviews.list_reviews(conn)
    by_project = Counter((r["project_slug"] or "", r["project_name"] or "No project") for r in items)
    if scope:
        items = [r for r in items if _in_scope(scope, r["project_id"])]
    return page(request, conn, "inbox", rows=inbox.open_tasks(conn), targets=inbox.targets(conn),
                items=items, review_projects=sorted(by_project.items(), key=lambda kv: -kv[1]))


@router.get("/projects", response_class=HTMLResponse)
def projects_page(request: Request, conn=Depends(get_conn)):
    from watson.core import companies, users
    names = users.names(conn)
    cos = [{**c, "member_names": [names.get(users.owner_email(), "")] * bool(users.owner_email())
            + [names.get(e, e) for e in c["members"]]} for c in companies.list_companies(conn)]
    return page(request, conn, "projects", projects=projects.list_projects(conn, include_archived=True),
                companies=cos)


@router.get("/projects/new", response_class=HTMLResponse)
def new_project_page(request: Request, conn=Depends(get_conn)):
    return page(request, conn, "project_new", active="projects")


@router.get("/projects/{ref}", response_class=HTMLResponse)
def project_page(ref: str, request: Request, conn=Depends(get_conn)):
    from watson.core import users
    project = _or_404(projects.get_project, conn, ref)
    members = [{**u, "on": project["id"] in users.project_access(conn, u["email"])}
               for u in users.list_users(conn) if u["role"] == "member"] if not project["owner"] else []
    from watson.core import docs
    return page(request, conn, "project", active="projects", project=project, members=members,
                n_docs=docs.counts(conn).get(project["id"], 0),
                tasks=tasks.list_tasks(conn, project=project["id"], who=_who(request)),
                log=activity.recent(conn, "project", project["id"], limit=15))


def _subtasks(conn, scope) -> dict[int, list[dict]]:
    """parent id -> its subtasks (not archived, oldest first), for the inline panels."""
    out: dict[int, list[dict]] = {}
    for t in tasks.list_tasks(conn, project=scope["id"] if scope else None, include_closed=True):
        if t["parent_id"] and t["status"] != "archived":
            out.setdefault(t["parent_id"], []).append(t)
    for subs in out.values():
        subs.sort(key=lambda t: t["number"])
    return out


VIEW_COOKIE = "watson_view"
BOARD_COLUMNS = ("todo", "in_progress", "to_deploy", "blocked", "deferred", "done")

SORTS = {
    "id": lambda t: (t["project_key"], t["number"]),
    "title": lambda t: t["title"].lower(),
    "project": lambda t: (t["project_name"] or "").lower(),
    "status": lambda t: list(STATUSES).index(t["status"]),
    "priority": lambda t: PRIORITY_RANK.get(t["priority"] or "", 4),
    "due": lambda t: t["due_date"] or "9999",
    "planned": lambda t: t["planned_date"] or "9999",
    "logged": lambda t: t.get("logged_on") or "0000",
    "updated": lambda t: t["updated_at"],
}


@router.get("/board", response_class=HTMLResponse)
def board_page(request: Request, conn=Depends(get_conn)):
    return _tasks_view(request, conn, "board")


@router.get("/list", response_class=HTMLResponse)
def list_page(request: Request, conn=Depends(get_conn)):
    return _tasks_view(request, conn, "list")


def _tasks_view(request: Request, conn, view: str) -> HTMLResponse:
    """Tasks, as a Kanban board or a sortable list: one page, one set of filters (search,
    status, priority, tag, origin, plus the header's project and Mine / All); the
    Board | List switch keeps them. Board: open statuses + Done from the last 14 days."""
    p = request.query_params
    f = {k: (p.get(k) or "").strip() for k in ("status", "priority", "q", "origin", "sort", "tag")}
    f["status"] = f["status"] or "open"
    f["dir"] = "desc" if p.get("dir") == "desc" else "asc"
    f["tag"] = f["tag"].lstrip("#").lower()
    status = f["status"]
    scope = _scope(request, conn)
    pid = scope["id"] if scope else None
    board = view == "board"
    if board:  # the board's columns are the statuses: Open shows them all
        statuses = {"open": None, "all": None, "review": None, "closed": ["done"]}.get(
            status, [status] if status in BOARD_COLUMNS else None)
        include_closed = True
    else:
        statuses = {"open": None, "all": list(STATUSES), "closed": ["done", "archived"],
                    "review": None}.get(status, [status] if status in STATUSES else None)
        include_closed = status in ("all", "closed")
    rows = tasks.list_tasks(conn, project=pid, status=statuses, removed_only=status == "review",
                            search=f["q"] or None, include_closed=include_closed, who=_who(request))
    if f["priority"]:
        rows = [t for t in rows if (t["priority"] or "none") == f["priority"]]
    board_from = (date.fromisoformat(db.today()) - timedelta(days=14)).isoformat()

    def visible(rows):
        """What the page shows: subtasks sit in their parent's panel (listed on their own only
        when the parent isn't); Board cards are top-level, Done only from the last 14 days."""
        shown = {t["id"] for t in rows}
        rows = [t for t in rows if t["parent_id"] not in shown]
        if board:
            rows = [t for t in rows if not t["parent_id"] and t["status"] in BOARD_COLUMNS
                    and (statuses is None or t["status"] in statuses)
                    and not (t["status"] == "done" and status != "closed"
                             and (t["completed_at"] or "") < board_from)]
        return rows

    def of_origin(rows, key):
        if key == "auto":
            return [t for t in rows if t["source_kind"] is not None]
        return [t for t in rows if origin(t) == key]

    def tagged(rows, tag):
        return [t for t in rows if tag in t["tags"]] if tag else rows

    # The origin menu and the tag pills count what each choice would show with the other filters.
    origins = Counter({k: len(visible(of_origin(tagged(rows, f["tag"]), k))) for k in ORIGINS})
    if f["origin"]:
        rows = of_origin(rows, f["origin"])
    tag_pills = _tag_pills(rows, visible, f["tag"], status in ("closed", "done", "archived"))
    rows = tagged(rows, f["tag"])
    if f["sort"] in SORTS:
        rows.sort(key=SORTS[f["sort"]], reverse=f["dir"] == "desc")
    shown_tasks = visible(rows)
    if board:
        ids = {t["id"] for t in shown_tasks}
        ctx = {"columns": {s: [t for t in rows if t["id"] in ids and t["status"] == s]
                           for s in BOARD_COLUMNS if statuses is None or s in statuses}}
    else:
        ctx = {}
    shown = {t["id"] for t in rows}
    rows = [t for t in rows if t["parent_id"] not in shown]
    # The header count is open work; closed tasks count only when the filter asks for them.
    closed_view = status in ("closed", "done", "archived")
    count = sum(1 for t in shown_tasks if closed_view or t["status"] not in ("done", "archived"))
    filters = {k: v for k, v in f.items() if v and not (k == "status" and v == "open")
               and not (k == "dir" and v == "asc")}
    response = page(request, conn, "tasks", active="tasks", view=view, rows=rows, count=count, project=scope,
                    subs=_subtasks(conn, scope), tags=tag_pills, f=f, filters=filters,
                    count_label="closed" if closed_view else "open",
                    origins=[(k, v, origins[k]) for k, v in ORIGINS.items() if origins[k] or f["origin"] == k], **ctx)
    response.set_cookie(VIEW_COOKIE, view, max_age=365 * 86400, httponly=True, samesite="lax",
                        secure="cf-ray" in request.headers)
    return response


@router.get("/tasks", include_in_schema=False)
def tasks_page(request: Request):
    """The nav's Tasks link: the view I used last."""
    view = "list" if request.cookies.get(VIEW_COOKIE) == "list" else "board"
    qs = request.url.query
    return RedirectResponse(f"/{view}" + (f"?{qs}" if qs else ""), status_code=302)


@router.get("/tasks/new", response_class=HTMLResponse)
def new_task_page(request: Request, project: str = "", conn=Depends(get_conn)):
    return page(request, conn, "task_new", active="tasks", projects=projects.list_projects(conn),
                tag_suggestions=tasks.tags_in_use(conn),
                project=project)


@router.get("/tasks/{ref}", response_class=HTMLResponse)
def task_page(ref: str, request: Request, conn=Depends(get_conn)):
    task = _or_404(tasks.get_task, conn, ref)
    if task["ref"] != ref.upper():
        return RedirectResponse(f"/tasks/{task['ref']}", status_code=302)  # old alias
    links = [dict(r) for r in conn.execute(
        "SELECT l.*, s.name AS source_name FROM task_links l JOIN sources s ON s.id = l.source_id"
        " WHERE l.task_id = ?", (task["id"],))]
    subtasks = [] if task["parent_id"] else tasks.list_tasks(conn, parent=task["id"], include_closed=True)
    subtasks = sorted((s for s in subtasks if s["status"] != "archived"), key=lambda s: s["number"])
    return page(request, conn, "task", active="tasks", task=task, links=links, subtasks=subtasks,
                tag_suggestions=tasks.tags_in_use(conn, task["project_id"]) or tasks.tags_in_use(conn),
                projects=projects.list_projects(conn), people=_assignees(conn, task), assigned=[n.lower() for n in tasks.split_assignees(task["assignee"])],
                log=activity.recent(conn, "task", task["id"], limit=30))


def _assignees(conn, task: dict) -> list[str]:
    """Individual names to offer for Assigned to: people with board access, the task's
    company team, then names used on the project's tasks ("Sushma/Bhaskar" counts as two)."""
    from watson.core import companies, users
    names = [u["name"] or u["email"].split("@")[0] for u in users.list_users(conn)]
    co = conn.execute("SELECT company_id FROM projects WHERE id = ?", (task["project_id"],)).fetchone()
    names += next((c["team"] for c in companies.list_companies(conn) if co and c["id"] == co["company_id"]), [])
    for r in conn.execute(
            "SELECT assignee, COUNT(*) n FROM tasks WHERE project_id = ? AND assignee IS NOT NULL AND assignee != ''"
            " AND deleted_at IS NULL GROUP BY assignee ORDER BY n DESC", (task["project_id"],)):
        names += tasks.split_assignees(r["assignee"])
    names += tasks.split_assignees(task["assignee"])
    return tasks.split_assignees([n for n in names if n and n.strip() and n.strip().upper() != "TBD"])


@router.get("/review", include_in_schema=False)
def review_page():
    return RedirectResponse("/inbox#decide", status_code=302)  # Needs review lives in the Inbox


@router.get("/meetings", response_class=HTMLResponse)
def meetings_page(request: Request, conn=Depends(get_conn)):
    from watson.sources import meetings
    return page(request, conn, "meetings", items=meetings.list_meetings(conn),
                waiting=meetings.pending_notes(conn),
                has_google=bool([s for s in projects.list_sources(conn, kind="google") if s["enabled"]]))


def _code_hosts(conn) -> list[dict]:
    """GitHub (gh CLI login) and GitLab (Keychain token): connected? how many repos use each."""
    import subprocess
    from watson.sources.git import keychain_service
    from watson.core.projects import GITLAB_HOSTS
    repos = projects.list_sources(conn, kind="git")
    out = []
    gh = subprocess.run(["/opt/homebrew/bin/gh", "auth", "status", "--hostname", "github.com"],
                        capture_output=True, text=True)
    m = re.search(r"account (\S+)", gh.stdout + gh.stderr)
    out.append({"name": "GitHub", "host": "github.com", "ok": gh.returncode == 0,
                "detail": f"signed in as {m[1]} (gh CLI)" if gh.returncode == 0 and m else "gh CLI not signed in",
                "repos": sum(1 for r in repos if r["locator"].startswith("github.com/"))})
    for host in sorted(GITLAB_HOSTS):
        ok = subprocess.run(["/usr/bin/security", "find-generic-password", "-a", "watson", "-s",
                             keychain_service(host)], capture_output=True).returncode == 0
        out.append({"name": "GitLab", "host": host, "ok": ok,
                    "detail": "read_repository token in Keychain" if ok else "no token in Keychain",
                    "repos": sum(1 for r in repos if r["locator"].startswith(host + "/"))})
    return out


SETTINGS_TABS = {"people": "People & access", "companies": "Companies", "google": "Google accounts", "whatsapp": "WhatsApp", "code": "Code hosts",
                 "claude": "Claude connectors", "activity": "Activity & logs", "general": "General"}


@router.get("/settings", response_class=HTMLResponse)
def settings_home(connected: str = "", error: str = ""):
    if connected or error:  # Google connect results (older links)
        q = f"connected={quote(connected)}" if connected else f"error={quote(error)}"
        return RedirectResponse(f"/settings/google?{q}", status_code=302)
    return RedirectResponse("/settings/people", status_code=302)


@router.get("/settings/{tab}", response_class=HTMLResponse)
def settings_page(tab: str, request: Request, connected: str = "", error: str = "", conn=Depends(get_conn)):
    import os
    from watson import service
    from watson.core import oauth, users
    if tab not in SETTINGS_TABS:
        raise HTTPException(404, "No such settings page")
    google_accounts = [s for s in projects.list_sources(conn, kind="google") if s["enabled"]]
    people = [{**u, "access": users.project_access(conn, u["email"])} for u in users.list_users(conn)]
    grants = oauth.list_grants(conn)
    names = users.names(conn)
    counts = {"people": len(people), "google": len(google_accounts), "claude": len(grants),
              "code": sum(1 for h in _code_hosts(conn) if h["ok"]),
              "activity": sum(1 for s in projects.list_sources(conn) if s["enabled"] and s["last_error"])}
    ctx = {"tab": tab, "tabs": SETTINGS_TABS, "counts": counts, "connected": connected, "error": error}
    if tab == "activity":  # changes + sync runs; the count is failing sources
        from watson.web import activity_view
        show_all = request.query_params.get("all") == "1"
        days, hidden = activity_view.entries(conn, show_minor=show_all)
        return page(request, conn, "activity", active="settings", **ctx, days=days, hidden=hidden,
                    show_all=show_all, runs=activity_view.sync_runs(conn))
    if tab == "companies":
        from watson.core import companies
        shared = [p for p in projects.list_projects(conn, include_archived=True) if not p["owner"]]
        ctx.update(companies=companies.list_companies(conn), shared_projects=shared,
                   members=[u for u in people if u["role"] == "member"], names=names)
    if tab == "people":
        from watson.core import companies
        ctx.update(people=people, members=[u for u in people if u["role"] == "member"],
                   shared_projects=[p for p in projects.list_projects(conn) if not p["owner"]],
                   companies=companies.list_companies(conn))
    elif tab == "google":
        from watson.sources import emailtasks
        from watson.core import companies
        ctx.update(companies=companies.list_companies(conn))
        ctx.update(google_accounts=google_accounts, sync_minutes=service.SYNC_INTERVAL // 60,
                   email_stats={a["id"]: emailtasks.stats(conn, a["id"]) for a in google_accounts}, today=db.today())
    elif tab == "whatsapp":
        from watson.sources import whatsapp
        st = whatsapp.status(conn)
        watched = whatsapp.chats(conn)
        ids = {c["jid"] for c in watched}
        try:
            available = [c for c in whatsapp.list_chats() if c["jid"] not in ids]
        except WatsonError:
            available = []
        ctx.update(wa=st, watched=watched, available=available, sync_minutes=service.SYNC_INTERVAL // 60,
                   all_projects=[p for p in projects.list_projects(conn) if not p["is_inbox"]])
    elif tab == "code":
        ctx.update(code_hosts=_code_hosts(conn))
    elif tab == "claude":
        ctx.update(grants=[{**g, "who": names.get(g["email"], g["email"])} for g in grants])
    else:
        ctx.update(access={"team": os.environ.get("WATSON_ACCESS_TEAM_DOMAIN", "-"),
                           "owner": os.environ.get("WATSON_OWNER_EMAIL", "-")},
                   automation={"sync_minutes": service.SYNC_INTERVAL // 60,
                               "archive_days": service.AUTO_ARCHIVE_DAYS})
    return page(request, conn, "settings", **ctx)


@router.get("/google/connect")
def google_connect(login_hint: str = ""):
    from watson.sources import google
    try:
        return RedirectResponse(google.auth_url(login_hint or None), status_code=302)
    except WatsonError as e:
        return RedirectResponse(f"/settings/google?error={quote(str(e))}", status_code=302)


@router.get("/oauth/google/callback")
def google_callback(code: str = "", state: str = "", error: str = "", conn=Depends(get_conn)):
    from watson.sources import google
    if error:
        return RedirectResponse(f"/settings/google?error={quote('Google: ' + error)}", status_code=302)
    try:
        src = google.finish_connect(conn, ME, code, state)
    except WatsonError as e:
        return RedirectResponse(f"/settings/google?error={quote(str(e))}", status_code=302)
    _sync_soon()
    return RedirectResponse(f"/settings/google?connected={quote(src['locator'])}", status_code=302)


@router.get("/meetings/{meeting_id}", response_class=HTMLResponse)
def meeting_page(meeting_id: int, request: Request, conn=Depends(get_conn)):
    from watson.sources import meetings
    m = _or_404(meetings.get_meeting, conn, meeting_id)
    unclear = [r for r in reviews.list_reviews(conn)
               if r["kind"] == "meeting_item" and r["payload"].get("meeting_id") == meeting_id]
    return page(request, conn, "meeting", active="meetings", m=m, unclear=unclear)


@router.get("/icons/{name}")
def project_icon(name: str):
    from watson.sources.projectmeta import icon_path
    path = icon_path(name)
    if not path:
        raise HTTPException(404)
    # Logos are third-party files: never let one run as a page on this origin.
    return FileResponse(path, headers={
        "Cache-Control": "public, max-age=604800, immutable", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})


@router.get("/activity")
def activity_page(all: int = 0):
    return RedirectResponse("/settings/activity" + ("?all=1" if all else ""), status_code=302)


# -- JSON API ----------------------------------------------------------------

def _csrf(x_watson: str | None = Header(None)):
    if x_watson != "1":
        raise HTTPException(403, "missing X-Watson header")


api = APIRouter(prefix="/api", dependencies=[Depends(_csrf)])


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except WatsonError as e:
        raise HTTPException(400, str(e)) from None


def _or_404(fn, *args):
    try:
        return fn(*args)
    except WatsonError as e:
        raise HTTPException(404, str(e)) from None


@api.post("/tasks")
async def api_add_task(request: Request, conn=Depends(get_conn)):
    body = await request.json()
    title, project = body.pop("title", ""), body.pop("project", None)
    task = _call(tasks.add_task, conn, ME, title, project=project, **body)
    return {"ref": task["ref"]}


@api.post("/tasks/{ref}")
async def api_update_task(ref: str, request: Request, conn=Depends(get_conn)):
    applied = _call(tasks.update_task, conn, ME, ref, **(await request.json()))
    task = tasks.get_task(conn, ref)
    return {"ref": task["ref"], "applied": {k: v[1] for k, v in applied.items()},
            "status": task["status"]}


@api.post("/projects")
async def api_add_project(request: Request, conn=Depends(get_conn)):
    b = await request.json()
    repos = [r.strip() for r in (b.get("repos") or "").replace(",", "\n").splitlines() if r.strip()]
    if b.get("company"):
        _owner_only()
    p = _call(projects.create_project, conn, ME, b.get("name", ""), b.get("type", ""),
              b.get("priority") or "medium", b.get("context") or "", repos, key=b.get("key") or None,
              url=b.get("url") or None)
    if b.get("company"):
        from watson.core import companies
        _call(companies.set_project_company, conn, ME, p["slug"], b["company"])
    if repos:
        _sync_soon()
    return {"slug": p["slug"]}


@api.post("/projects/{ref}")
async def api_update_project(ref: str, request: Request, conn=Depends(get_conn)):
    b = await request.json()
    if "company" in b:
        from watson.core import companies
        _owner_only()
        _call(companies.set_project_company, conn, ME, ref, b.pop("company") or None)
    p = _call(projects.update_project, conn, ME, ref, **b) if b else _call(projects.get_project, conn, ref)
    return {"slug": p["slug"]}


@api.post("/projects/{ref}/repos")
async def api_link_repo(ref: str, request: Request, conn=Depends(get_conn)):
    repo = (await request.json()).get("repo", "")
    from watson.sources import gsheet
    src = _call(gsheet.link if gsheet.is_sheet_url(repo) else projects.link_repo, conn, ME, ref, repo)
    _sync_soon()
    return {"locator": src["locator"]}


@api.post("/tasks/{ref}/delete")
async def api_delete_task(ref: str, request: Request, conn=Depends(get_conn)):
    t = _call(tasks.delete_task, conn, ME, ref)
    on_task_page = f"/tasks/{t['ref']}" in (request.headers.get("referer") or "")
    return {"message": f"Deleted {t['ref']}", "remove": "[data-ref]", "undo": f"/api/tasks/{t['ref']}/restore",
            **({"redirect": f"/projects/{t['project_slug']}"} if on_task_page else {})}


@api.post("/sources/{source_id}/unlink")
def api_unlink_source(source_id: int, conn=Depends(get_conn)):
    r = _call(projects.unlink_source, conn, ME, source_id)
    return {"message": f"Unlinked {r['source']}: {r['kept']} tasks kept (also in other sources), {r['deleted']} deleted"}


@api.post("/inbox/suggest")
def api_inbox_suggest(conn=Depends(get_conn)):
    from watson import ai
    from watson.core import inbox
    try:
        return {"suggestions": inbox.suggest(conn)}
    except ai.AIError as e:
        raise HTTPException(502, f"AI suggestion failed: {e}") from None


@api.post("/tasks/{ref}/restore")
def api_restore_task(ref: str, conn=Depends(get_conn)):
    t = _call(tasks.restore_task, conn, ME, ref)
    return {"message": f"Restored {t['ref']}", "ref": t["ref"]}


@api.post("/reviews/{review_id}/unskip")
def api_unskip(review_id: int, conn=Depends(get_conn)):
    _call(reviews.unskip, conn, ME, review_id)
    return {"message": "Back in the Inbox"}


@api.post("/reviews/{review_id}")
async def api_resolve(review_id: int, request: Request, conn=Depends(get_conn)):
    body = await request.json()
    r = _call(reviews.resolve, conn, ME, review_id, body.get("decision", ""), body.get("project"))
    return {"resolution": r["resolution"]}


@api.post("/reviews/{review_id}/project")
async def api_review_project(review_id: int, request: Request, conn=Depends(get_conn)):
    r = _call(reviews.set_project, conn, ME, review_id, (await request.json()).get("project", ""))
    return {"message": f"Will be added to {r['project']['name']}", "project": r["project"]["name"]}


@api.post("/google/{source_id}/disconnect")
def api_google_disconnect(source_id: int, conn=Depends(get_conn)):
    from watson.sources import google
    _call(google.disconnect, conn, ME, source_id)
    return {"message": "Disconnected"}


@api.post("/connector/{client_id}/revoke")
def api_revoke_connector(client_id: str, conn=Depends(get_conn)):
    from watson.core import oauth
    n = _call(oauth.revoke_client, conn, ME, client_id)
    return {"message": f"Revoked ({n} tokens)"}


@api.post("/users")
async def api_add_user(request: Request, conn=Depends(get_conn)):
    from watson.core import users
    b = await request.json()
    u = _call(users.add_user, conn, ME, b.get("email", ""), b.get("name", ""))
    return {"ref": u["email"]}


@api.post("/users/{email}/projects")
async def api_user_project(email: str, request: Request, conn=Depends(get_conn)):
    from watson.core import users
    b = await request.json()
    project = _call(projects.get_project, conn, b.get("project", ""))
    _call(users.set_project_access, conn, ME, email, project["id"], bool(b.get("enabled")))
    return {"message": f"{project['name']} {'enabled' if b.get('enabled') else 'disabled'} for {email}"}


@api.post("/companies")
async def api_add_company(request: Request, conn=Depends(get_conn)):
    from watson.core import companies
    _owner_only()
    b = await request.json()
    c = _call(companies.create_company, conn, ME, b.get("name", ""), key=b.get("key") or None,
              general_type=b.get("type") or "own_product", team=_team(b.get("team")))
    return {"slug": c["slug"], "message": f"Added {c['name']} with its general project {c['key']}"}


def _team(value) -> list[str]:
    if isinstance(value, list):
        return value
    return [n for n in (value or "").replace("\n", ",").split(",") if n.strip()]


@api.post("/companies/{ref}")
async def api_update_company(ref: str, request: Request, conn=Depends(get_conn)):
    from watson.core import companies
    _owner_only()
    b = await request.json()
    c = _call(companies.update_company, conn, ME, ref, name=b.get("name"),
              team=_team(b["team"]) if "team" in b else None)
    return {"slug": c["slug"], "message": f"Saved {c['name']}"}


@api.post("/companies/{ref}/members")
async def api_company_member(ref: str, request: Request, conn=Depends(get_conn)):
    from watson.core import companies
    _owner_only()
    b = await request.json()
    _call(companies.set_member, conn, ME, ref, b.get("email", ""), bool(b.get("enabled")))
    return {"message": f"{b.get('email')} {'added to' if b.get('enabled') else 'removed from'} the company"}


@api.post("/companies/{ref}/projects")
async def api_company_project(ref: str, request: Request, conn=Depends(get_conn)):
    from watson.core import companies
    _owner_only()
    b = await request.json()
    p = _call(companies.set_project_company, conn, ME, b.get("project", ""),
              ref if b.get("enabled", True) else None)
    return {"message": f"{p['name']} {'moved to ' + p['company_name'] if p['company_name'] else 'has no company now'}"}


@api.post("/users/{email}/remove")
def api_remove_user(email: str, conn=Depends(get_conn)):
    from watson.core import users
    _call(users.remove_user, conn, ME, email)
    return {"message": f"Removed {email}"}


@api.post("/calendar/{event_id}/dismiss")
async def api_dismiss_event(event_id: int, request: Request, conn=Depends(get_conn)):
    from watson.sources import calendar
    series = bool((await request.json()).get("series"))
    calendar.dismiss(conn, event_id, series=series)
    return {"message": "Skipped this series" if series else "Marked as no notes needed"}


@api.post("/meetings/{meeting_id}/minutes")
async def api_save_minutes(meeting_id: int, request: Request, conn=Depends(get_conn)):
    from watson.sources import meetings
    text = (await request.json()).get("minutes", "")
    if not text.strip():
        raise HTTPException(400, "Minutes can't be empty")
    _call(meetings.save_minutes, conn, ME, meeting_id, text)
    return {"message": "Minutes saved"}


@api.post("/meetings/{meeting_id}/minutes/rewrite")
def api_rewrite_minutes(meeting_id: int, conn=Depends(get_conn)):
    from watson.sources import meetings
    _call(meetings.rewrite_minutes, conn, meeting_id)
    _sync_soon()
    return {"message": "Rewriting the minutes (a minute or two)"}


@api.post("/meetings/notes/{note_id}/retry")
def api_retry_note(note_id: int, conn=Depends(get_conn)):
    from watson.sources import meetings
    _call(meetings.retry, conn, note_id)
    _sync_soon()
    return {"message": "Queued again"}


@api.post("/google/{source_id}/company")
async def api_google_company(source_id: int, request: Request, conn=Depends(get_conn)):
    """Owner only: the mailbox's company (emails no project fits go to its General project)."""
    from watson.sources import emailtasks
    _owner_only()
    company = (await request.json()).get("company") or None
    src = _call(emailtasks.set_company, conn, ME, source_id, company)
    return {"message": f"{src['locator']}: {'company ' + company if company else 'no company (Inbox)'}"}


@api.post("/google/{source_id}/email-tasks")
async def api_email_tasks(source_id: int, request: Request, conn=Depends(get_conn)):
    """Owner only: turn tasks from ordinary emails on (from a date) or off for an account."""
    from watson.core import users
    from watson.sources import emailtasks
    if not users.is_owner(users.current()) and users.current():
        raise HTTPException(403)
    start = (await request.json()).get("since") or None
    _call(emailtasks.configure, conn, me("board"), source_id, start)
    if start:
        _sync_soon()
    return {"message": f"Email tasks on from {start}" if start else "Email tasks off"}


def _owner_only():
    from watson.core import users
    if users.current() and not users.is_owner(users.current()):
        raise HTTPException(403)


@api.post("/whatsapp/watch")
async def api_whatsapp_watch(request: Request, conn=Depends(get_conn)):
    """Owner only: start reading a WhatsApp chat (from its start date)."""
    from watson.sources import whatsapp
    _owner_only()
    b = await request.json()
    c = _call(whatsapp.watch, conn, ME, b.get("jid", ""), b.get("since") or None, b.get("project") or None)
    _sync_soon()
    return {"message": f"Reading {c['name']} from {c['since']}"}


@api.post("/whatsapp/chats/{chat_id}")
async def api_whatsapp_chat(chat_id: int, request: Request, conn=Depends(get_conn)):
    """Owner only: turn a chat off / on, change its start date or default project."""
    from watson.sources import whatsapp
    _owner_only()
    b = await request.json()
    c = _call(whatsapp.update_chat, conn, ME, chat_id, enabled=b.get("enabled"), since=b.get("since") or None,
              project=b.get("project"))
    if c["enabled"] and c["status"] == "pending":
        _sync_soon()
    return {"message": f"{c['name']}: {'reading' if c['enabled'] else 'stopped'}"}


@api.post("/sync")
async def api_sync(request: Request, conn=Depends(get_conn)):
    """Sync everything, or only the project picked in the header."""
    ref = (await request.json()).get("project") if await request.body() else None
    if not ref:
        _sync_soon()
        return {"ok": True, "message": "Sync started"}
    if ref.startswith("@"):  # a company: each of its projects
        from watson.core import companies
        c = _call(companies.get_company, conn, ref)
        ids = [i for i in companies.project_ids(conn, c["id"])
               if projects.list_sources(conn, project_id=i, enabled_only=True)]
        name = c["name"]
    else:
        p = _call(projects.get_project, conn, ref)
        ids = [p["id"]] if projects.list_sources(conn, project_id=p["id"], enabled_only=True) else []
        name = p["name"]
    if not ids:
        return {"ok": True, "message": f"{name} has no linked repos to sync"}
    threading.Thread(target=_sync_project, args=(ids,), daemon=True).start()
    return {"ok": True, "message": f"Syncing {name}"}


def _sync_project(project_ids: list[int]) -> None:
    from watson.sources import sync
    conn = db.connect()
    try:
        for project_id in project_ids:
            sync.sync_project(conn, project_id)
    finally:
        conn.close()


def _sync_soon():
    from watson import service
    threading.Thread(target=service.request_sync, daemon=True).start()


router.include_router(api)
