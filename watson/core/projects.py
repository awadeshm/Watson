"""Projects and the sources linked to them. Project fields are always mine."""
import json
import os
import re
import sqlite3

from watson.core import WatsonError, activity
from watson.db import now, today, transaction
from watson.model import PRIORITIES, PRIORITY_RANK, PROJECT_TYPES, Actor

PROJECT_FIELDS = {"name", "key", "type", "priority", "context", "status", "url"}
INBOX = "Inbox"


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"


def normalize_key(value: str) -> str:
    k = value.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9]{1,5}", k):
        raise WatsonError(f"Project key {value!r} must be 2-6 letters/digits, starting with a letter")
    return k


def normalize_url(value: str | None) -> str | None:
    """'saasinsights.com' -> 'https://saasinsights.com'; '' -> None."""
    v = (value or "").strip()
    if not v:
        return None
    if not re.match(r"^https?://", v, re.I):
        v = "https://" + v
    if not re.fullmatch(r"https?://[\w.-]+\.[a-z]{2,}(:\d+)?(/\S*)?", v, re.I):
        raise WatsonError(f"{value!r} doesn't look like a website URL")
    return v.rstrip("/") if v.count("/") == 3 else v


def derive_key(conn: sqlite3.Connection, name: str) -> str:
    """A short, distinct key: initials of the words, camelCase humps included
    ('Curate App' -> CA, 'emailEddie' -> EE, 'Workspace AddOns' -> WAO), else the
    first letters ('Ratsense' -> RA). On a clash try longer letter variants
    before falling back to a number."""
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", name)
    letters = re.sub(r"[^A-Z0-9]", "", "".join(words).upper())
    initials = "".join(w[0] for w in words).upper()
    candidates = []
    if len(initials) >= 2:
        candidates += [initials[:4], initials[:3], initials[:2]]
    candidates += [letters[:n] for n in (2, 3, 4)]
    if words:
        candidates += [(initials[:1] + w[1:3]).upper() for w in words]
    taken = {r[0] for r in conn.execute("SELECT key FROM projects")}
    for key in dict.fromkeys(c for c in candidates if len(c) >= 2 and c[0].isalpha()):
        if key not in taken:
            return key
    base, n = (candidates[0] if candidates else "PX")[:4], 2
    while f"{base}{n}" in taken:
        n += 1
    return f"{base}{n}"


def normalize_type(value: str) -> str:
    v = value.strip().lower().replace(" ", "_").replace("-", "_")
    v = {"product": "own_product", "own": "own_product", "ownproduct": "own_product"}.get(v, v)
    if v not in PROJECT_TYPES:
        raise WatsonError(f"Unknown project type {value!r}; use one of {', '.join(PROJECT_TYPES.values())}")
    return v


def normalize_priority(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    v = value.strip().lower()
    v = {"p0": "urgent", "p1": "high", "p2": "medium", "p3": "low", "med": "medium"}.get(v, v)
    if v not in PRIORITIES:
        raise WatsonError(f"Unknown priority {value!r}; use urgent, high, medium or low")
    return v


# Git hosts Watson can mirror. GitHub uses the gh credential helper; GitLab hosts
# use a read_repository token from the macOS Keychain (see watson/sources/git.py).
GITLAB_HOSTS = {"gitlab.com"} | {h.strip().lower() for h in
                                 os.environ.get("WATSON_GITLAB_HOSTS", "").split(",") if h.strip()}
GIT_HOSTS = {"github.com"} | GITLAB_HOSTS
_SEGMENT = re.compile(r"^[\w.-]+$")


def parse_repo(repo: str) -> tuple[str, str]:
    """'owner/repo' (GitHub), or a GitHub/GitLab URL or SSH remote (GitLab paths may
    have nested groups) -> (locator 'host/path', https clone URL)."""
    s = repo.strip().removesuffix("/").removesuffix(".git")
    m = re.match(r"^(?:(?:https?|ssh)://)?(?:git@)?([\w.-]+)[/:](.+)$", s)
    if m and m.group(1).lower() in GIT_HOSTS:
        host, path = m.group(1).lower(), m.group(2)
    else:
        host, path = "github.com", s
    parts = path.split("/")
    ok = all(_SEGMENT.match(p) for p in parts) and (len(parts) == 2 if host == "github.com" else len(parts) >= 2)
    if not ok:
        raise WatsonError(f"Can't read {repo!r} as a repo; use owner/repo for GitHub or a full "
                          f"GitLab URL like https://gitlab.com/group/repo")
    return f"{host}/{path}", f"https://{host}/{path}.git"


def get_project(conn: sqlite3.Connection, ref: str | int) -> dict:
    """Find a project by id, slug or name (case-insensitive). "Inbox" means the
    acting person's own Inbox; other people's private projects don't exist here."""
    from watson.core import users
    s = str(ref).strip()
    if s.lower() in ("inbox", "in") and users.current() is not None:
        return inbox(conn, None)
    cond, args = users.project_visible("projects")
    row = conn.execute(
        "SELECT * FROM projects WHERE (id = ? OR slug = ? OR lower(name) = lower(?) OR key = upper(?))"
        f" AND {cond} ORDER BY owner IS NOT NULL",
        (int(s) if s.isdigit() else -1, slugify(s), s, s, *args),
    ).fetchone()
    if not row:
        raise WatsonError(f"No project {ref!r}")
    project = dict(row)
    project.update(_company(conn, project))
    project["sources"] = list_sources(conn, project_id=project["id"], enabled_only=True)
    return project


def _company(conn, p: dict) -> dict:
    c = conn.execute("SELECT name, key, slug, general_project_id FROM companies WHERE id = ?",
                     (p.get("company_id"),)).fetchone() if p.get("company_id") else None
    return {"company_name": c["name"] if c else None, "company_key": c["key"] if c else None,
            "company_slug": c["slug"] if c else None, "is_general": bool(c and c["general_project_id"] == p["id"])}


def list_projects(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
    from watson.core import users
    cond, args = users.project_visible("p")
    rows = conn.execute(
        "SELECT p.*,"
        " SUM(t.status = 'todo') AS n_todo, SUM(t.status = 'in_progress') AS n_in_progress,"
        " SUM(t.status = 'blocked') AS n_blocked, SUM(t.status = 'deferred') AS n_deferred,"
        " SUM(t.status = 'done') AS n_done,"
        " SUM(t.status IN ('todo','in_progress','to_deploy','blocked') AND t.due_date < ?)"
        "   AS n_overdue,"
        " SUM(t.removed_from_source = 1 AND t.status != 'archived') AS n_removed"
        f" FROM projects p LEFT JOIN tasks t ON t.project_id = p.id AND t.deleted_at IS NULL WHERE {cond}"
        + ("" if include_archived else " AND p.status != 'archived'")
        + " GROUP BY p.id",
        (today(), *args),
    ).fetchall()
    projects = [{k: (v or 0) if k.startswith("n_") else v for k, v in dict(r).items()} for r in rows]
    for p in projects:
        p.update(_company(conn, p))
        p["sources"] = list_sources(conn, project_id=p["id"], enabled_only=True)
    projects.sort(key=lambda p: (p["status"] != "active", PRIORITY_RANK[p["priority"]], p["name"].lower()))
    return projects


def create_project(conn: sqlite3.Connection, actor: Actor, name: str, type: str,
                   priority: str = "medium", context: str = "", repos: list[str] = (),
                   key: str | None = None, url: str | None = None) -> dict:
    name = name.strip()
    if not name:
        raise WatsonError("Project name is required")
    slug = slugify(name)
    if conn.execute("SELECT 1 FROM projects WHERE slug = ?", (slug,)).fetchone():
        raise WatsonError(f"A project called {name!r} already exists")
    key = normalize_key(key) if key else derive_key(conn, name)
    if conn.execute("SELECT 1 FROM projects WHERE key = ?", (key,)).fetchone():
        raise WatsonError(f"Project key {key} is already used")
    values = {"name": name, "key": key, "type": normalize_type(type),
              "priority": normalize_priority(priority) or "medium", "context": context.strip(),
              "url": normalize_url(url)}
    with transaction(conn):
        ts = now()
        cur = conn.execute(
            "INSERT INTO projects (slug, name, key, type, priority, context, url, url_source,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (slug, values["name"], key, values["type"], values["priority"], values["context"],
             values["url"], ("me" if actor.is_me else "watson") if values["url"] else None, ts, ts),
        )
        activity.log(conn, actor, "project", cur.lastrowid, "create", values)
        for repo in repos:
            link_repo(conn, actor, cur.lastrowid, repo)
    return get_project(conn, cur.lastrowid)


def update_project(conn: sqlite3.Connection, actor: Actor, ref: str | int, **changes) -> dict:
    project = get_project(conn, ref)
    unknown = set(changes) - PROJECT_FIELDS
    if unknown:
        raise WatsonError(f"Can't change {', '.join(sorted(unknown))} on a project")
    if "type" in changes:
        changes["type"] = normalize_type(changes["type"])
    if "priority" in changes:
        changes["priority"] = normalize_priority(changes["priority"]) or "medium"
    if "key" in changes:
        changes["key"] = normalize_key(changes["key"])
        if conn.execute("SELECT 1 FROM projects WHERE key = ? AND id != ?",
                        (changes["key"], project["id"])).fetchone():
            raise WatsonError(f"Project key {changes['key']} is already used")
    if "status" in changes and changes["status"] not in ("active", "paused", "archived"):
        raise WatsonError("Project status is active, paused or archived")
    if "url" in changes:
        changes["url"] = normalize_url(changes["url"])
        if not actor.is_me and project["url_source"] == "me":
            changes.pop("url")  # my URL; Watson never replaces it
    if "name" in changes:
        changes["name"] = changes["name"].strip()
        if not changes["name"]:
            raise WatsonError("Project name can't be empty")
    diff = {k: (project[k], v) for k, v in changes.items() if project[k] != v}
    if not diff:
        return project
    with transaction(conn):
        if "key" in diff:  # old task IDs keep resolving
            conn.execute("INSERT OR IGNORE INTO task_aliases (ref, task_id, created_at)"
                         " SELECT ? || '-' || number, id, ? FROM tasks WHERE project_id = ?",
                         (project["key"], now(), project["id"]))
        sets = ", ".join(f"{k} = ?" for k in diff)
        conn.execute(f"UPDATE projects SET {sets}, updated_at = ? WHERE id = ?",
                     (*[v for _, v in diff.values()], now(), project["id"]))
        if "url" in diff:  # new site: refetch the logo
            conn.execute("UPDATE projects SET url_source = ?, icon = NULL WHERE id = ?",
                         (("me" if actor.is_me else "watson") if diff["url"][1] else None, project["id"]))
        activity.log(conn, actor, "project", project["id"], "update", diff)
    return get_project(conn, project["id"])


def set_meta(conn: sqlite3.Connection, project_id: int, **fields) -> None:
    """Housekeeping fields (icon, meta_checked_at); not user-visible changes, no activity entry."""
    unknown = set(fields) - {"icon", "meta_checked_at"}
    if unknown:
        raise WatsonError(f"Not a meta field: {', '.join(unknown)}")
    with transaction(conn):
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE projects SET {sets} WHERE id = ?", (*fields.values(), project_id))


def inbox(conn: sqlite3.Connection, actor: Actor | None, user: str | None = None) -> dict:
    """The acting person's private Inbox: tasks added without a project. The
    owner's is "Inbox" (key IN); a member's is "Inbox (Name)" (key IN + initial)."""
    from watson.core import users
    from watson.model import watson
    user = (user or users.acting_user() or "").lower() or None
    row = conn.execute("SELECT id FROM projects WHERE is_inbox = 1 AND owner IS ? ORDER BY id LIMIT 1",
                       (user,)).fetchone()
    if not row and users.is_owner(user):  # pre-008 Inbox not yet given to the owner
        row = conn.execute("SELECT id FROM projects WHERE is_inbox = 1 AND owner IS NULL").fetchone()
    if row:
        with users.acting(None):
            return get_project(conn, row["id"])
    first = (users.names(conn).get(user) or (user or "x").split("@")[0]).split()[0] if user else ""
    mine = not user or users.is_owner(user)
    name = INBOX if mine else f"{INBOX} ({first.title()})"
    key = "IN" if mine else next(
        (k for k in [f"IN{first[:1].upper()}", f"IN{first[:2].upper()}", f"IN{first[:3].upper()}"]
         if re.fullmatch(r"[A-Z][A-Z0-9]{1,5}", k)
         and not conn.execute("SELECT 1 FROM projects WHERE key = ?", (k,)).fetchone()), None)
    with users.acting(None):
        p = create_project(conn, actor or watson("inbox"), name, "personal", "low",
                           context="Private: tasks added without a project", key=key)
        with transaction(conn):
            conn.execute("UPDATE projects SET is_inbox = 1, owner = ? WHERE id = ?", (user, p["id"]))
        return get_project(conn, p["id"])


def link_repo(conn: sqlite3.Connection, actor: Actor, project_ref: str | int, repo: str) -> dict:
    project_id = get_project(conn, project_ref)["id"]
    locator, url = parse_repo(repo)
    existing = conn.execute(
        "SELECT * FROM sources WHERE kind = 'git' AND locator = ? AND project_id = ?",
        (locator, project_id),
    ).fetchone()
    if existing:
        if not existing["enabled"]:  # linked again after an unlink
            update_source(conn, existing["id"], enabled=1)
        return get_source(conn, existing["id"])
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO sources (kind, locator, name, project_id, config, created_at)"
            " VALUES ('git', ?, ?, ?, ?, ?)",
            (locator, locator.split("/", 1)[1], project_id, json.dumps({"url": url}), now()),
        )
        activity.log(conn, actor, "source", cur.lastrowid, "link",
                     {"project_id": [None, project_id], "locator": [None, locator]})
    return get_source(conn, cur.lastrowid)


def unlink_source(conn: sqlite3.Connection, actor: Actor, source_id: int) -> dict:
    """Take a repo / sheet off its project (my decision). The source stops syncing.
    Its tasks that another linked source also lists move to that source; tasks only
    it listed are deleted (tasks.delete_task: hidden, restorable). Returns counts."""
    from watson.core import tasks
    src = get_source(conn, source_id)
    if not src["project_id"] or not src["enabled"]:
        raise WatsonError("That source isn't linked to a project")
    moved = deleted = 0
    for r in conn.execute("SELECT t.id, t.source_id, (SELECT l2.source_id FROM task_links l2 JOIN sources s2"
                          " ON s2.id = l2.source_id WHERE l2.task_id = t.id AND l2.source_id != ? AND s2.enabled = 1"
                          " LIMIT 1) AS other FROM task_links l JOIN tasks t ON t.id = l.task_id"
                          " WHERE l.source_id = ? AND t.deleted_at IS NULL", (source_id, source_id)).fetchall():
        if r["other"]:
            if r["source_id"] == source_id:
                with transaction(conn):
                    conn.execute("UPDATE tasks SET source_id = ? WHERE id = ?", (r["other"], r["id"]))
            moved += 1
        else:
            tasks.delete_task(conn, actor, r["id"])
            deleted += 1
    from watson.core import docs
    docs.remove_source_docs(conn, source_id)
    with transaction(conn):
        conn.execute("UPDATE sources SET enabled = 0 WHERE id = ?", (source_id,))
        conn.execute("UPDATE reviews SET status = 'resolved', resolution = 'unlinked', resolved_at = ?"
                     " WHERE source_id = ? AND status = 'open'", (now(), source_id))
        activity.log(conn, actor, "source", source_id, "unlink",
                     {"project_id": [src["project_id"], None], "locator": [src["locator"], None]},
                     note=f"{moved} tasks kept via other sources, {deleted} deleted")
    return {"source": src["name"], "kept": moved, "deleted": deleted}


def get_source(conn: sqlite3.Connection, source_id: int) -> dict:
    row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
    if not row:
        raise WatsonError(f"No source {source_id}")
    return _source_dict(row)


def list_sources(conn: sqlite3.Connection, kind: str | None = None,
                 project_id: int | None = None, enabled_only: bool = False) -> list[dict]:
    sql, args = "SELECT * FROM sources WHERE 1=1", []
    if kind:
        sql, args = sql + " AND kind = ?", [*args, kind]
    if project_id is not None:
        sql, args = sql + " AND project_id = ?", [*args, project_id]
    if enabled_only:
        sql += " AND enabled = 1"
    return [_source_dict(r) for r in conn.execute(sql + " ORDER BY id", args)]


def update_source(conn: sqlite3.Connection, source_id: int, **fields) -> None:
    """Adapter bookkeeping (state, config, run timestamps, last_error)."""
    for k in ("state", "config"):
        if k in fields and not isinstance(fields[k], str):
            fields[k] = json.dumps(fields[k])
    with transaction(conn):
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE sources SET {sets} WHERE id = ?", (*fields.values(), source_id))


def _source_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["config"] = json.loads(d["config"])
    d["state"] = json.loads(d["state"])
    return d
