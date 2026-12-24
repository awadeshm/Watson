"""Tasks and the ownership rules.

Watson creates tasks and keeps title / details / source / source link / last
seen in sync with the source. Status, priority, due, planned, blocked reason,
effort, notes and tags become mine as soon as I set them (tracked in
tasks.user_fields). Watson never overrides a field I own, with one exception:
it may move a status I set *forward* (see model.STATUS_RANK) on source
evidence, e.g. the repo marks the task done. Watson never archives.
"""
import json
import re
import sqlite3
from datetime import date, timedelta

from watson.core import WatsonError, activity, reviews
from watson.core.projects import get_project, inbox, normalize_priority
from watson.db import now, today, transaction
from watson.model import (
    EDITABLE_TASK_FIELDS, OPEN_STATUSES, PRIORITY_RANK, STATUS_RANK, STATUSES, USER_OWNED_FIELDS,
    Actor,
)

# Fields Watson may only set when it creates the task, never afterwards.
WATSON_NEVER_UPDATES = {"notes", "planned_date", "project_id"}
WATSON_UPDATABLE = USER_OWNED_FIELDS | {"title", "details", "source_id", "source_url"}

_STATUS_ALIASES = {"to_do": "todo", "inprogress": "in_progress", "doing": "in_progress",
                   "wip": "in_progress", "complete": "done", "completed": "done",
                   "finished": "done", "later": "deferred", "on_hold": "deferred",
                   "todeploy": "to_deploy", "ready_to_deploy": "to_deploy", "deploy": "to_deploy",
                   "ready_for_release": "to_deploy", "pending_release": "to_deploy", "to_release": "to_deploy"}


def normalize_status(value: str) -> str:
    v = value.strip().lower().replace(" ", "_").replace("-", "_")
    v = _STATUS_ALIASES.get(v, v)
    if v not in STATUSES:
        raise WatsonError(f"Unknown status {value!r}; use {', '.join(STATUSES.values())}")
    return v


def _normalize(conn: sqlite3.Connection, changes: dict) -> dict:
    out = {}
    for field, value in changes.items():
        if isinstance(value, str):
            value = value.strip()
        if field == "status":
            value = normalize_status(value)
        elif field == "priority":
            value = normalize_priority(value)
        elif field in ("due_date", "planned_date", "logged_on"):
            value = _parse_date(value)
        elif field == "effort_hours":
            value = None if value in (None, "") else float(value)
            if value is not None and value < 0:
                raise WatsonError("Effort can't be negative")
        elif field == "project_id":
            value = None if value in (None, "") else get_project(conn, value)["id"]
        elif field == "title":
            if not value:
                raise WatsonError("Task title can't be empty")
        elif field in ("notes", "details"):
            value = value or ""
        elif field == "assignee":
            value = "/".join(split_assignees(value)) or None
        elif field == "blocked_reason":
            value = value or None
        elif field == "tags":
            value = normalize_tags(value)
        out[field] = value
    return out


def split_assignees(value) -> list[str]:
    """'Sushma/ Bhaskar', 'Akash, Dutta', ['A', 'B'] -> individual names (deduped, order kept).
    Stored joined with '/', so "mine" (assignee names me) keeps working."""
    parts = value if isinstance(value, list) else re.split(r"\s*(?:/|,|&|\band\b)\s*", str(value or ""))
    out: dict[str, str] = {}
    for n in parts:
        n = str(n).strip()
        if n and n.lower() not in out:
            out[n.lower()] = n
    return list(out.values())


TAG_MAX = 12


def normalize_tags(value) -> list[str]:
    """'iOS, #Android, web', 'ios web' or ['iOS', 'web'] -> ['ios', 'android', 'web']
    (lower case, order kept, no repeats; spaces inside a comma-separated tag become '-')."""
    if value in (None, ""):
        return []
    if isinstance(value, str):
        value = re.split(r"[,\n]+", value) if "," in value or "\n" in value else value.split()
    out = []
    for v in value:
        tag = re.sub(r"[^a-z0-9+._-]+", "-", str(v).strip().lstrip("#").lower()).strip("-")[:30]
        if tag and tag not in out:
            out.append(tag)
    if len(out) > TAG_MAX:
        raise WatsonError(f"At most {TAG_MAX} tags per task")
    return out


def _parse_date(value) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value.isoformat()
    word = str(value).strip().lower()
    if word in ("today", "tomorrow"):
        return (date.fromisoformat(today()) + timedelta(days=word == "tomorrow")).isoformat()
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise WatsonError(f"Dates are YYYY-MM-DD, got {value!r}") from None


def watson_may_set(task: dict, field: str, value) -> bool:
    """The ownership rule for one field change proposed by Watson."""
    if field in WATSON_NEVER_UPDATES:
        return False
    if field not in USER_OWNED_FIELDS:
        return True
    owned = field in task["user_fields"]
    if field == "status":
        if value == "archived" or task["status"] == "archived":
            return False
        if not owned:
            return True
        return STATUS_RANK[value] > STATUS_RANK[task["status"]]
    return not owned


def _task_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["ref"] = f"{d['project_key']}-{d['number']}"
    d["parent_ref"] = f"{d['project_key']}-{d['parent_number']}" if d.get("parent_number") else None
    d["user_fields"] = json.loads(d["user_fields"])
    d["tags"] = json.loads(d.get("tags") or "[]")
    d["auto_detected"] = bool(d["auto_detected"])
    d["removed_from_source"] = bool(d["removed_from_source"])
    d["status_label"] = STATUSES[d["status"]]
    t = today()
    d["overdue"] = bool(d["due_date"] and d["due_date"] < t and d["status"] in OPEN_STATUSES)
    return d


_SELECT = (
    "SELECT t.*, p.name AS project_name, p.slug AS project_slug, p.priority AS project_priority,"
    " p.key AS project_key, p.icon AS project_icon, p.url AS project_url,"
    " p.type AS project_type, s.kind AS source_kind, s.name AS source_name, s.locator AS source_locator,"
    " pt.number AS parent_number, pt.title AS parent_title,"
    " (SELECT COUNT(*) FROM tasks c WHERE c.parent_id = t.id AND c.status != 'archived'"
    "  AND c.deleted_at IS NULL) AS n_subtasks,"
    " (SELECT COUNT(*) FROM tasks c WHERE c.parent_id = t.id AND c.status = 'done'"
    "  AND c.deleted_at IS NULL) AS n_subtasks_done"
    " FROM tasks t LEFT JOIN projects p ON p.id = t.project_id"
    " LEFT JOIN tasks pt ON pt.id = t.parent_id"
    " LEFT JOIN sources s ON s.id = t.source_id"
)


def resolve_ref(conn: sqlite3.Connection, ref: str | int) -> int:
    """'PE-12' (or an old alias of it) -> internal tasks.id. Ints are internal ids."""
    if isinstance(ref, int):
        return ref
    s = str(ref).strip().upper()
    m = re.fullmatch(r"([A-Z][A-Z0-9]*)-(\d+)", s)
    if not m:
        raise WatsonError(f"{ref!r} isn't a task ID like PE-12")
    row = conn.execute("SELECT t.id FROM tasks t JOIN projects p ON p.id = t.project_id"
                       " WHERE p.key = ? AND t.number = ? AND t.deleted_at IS NULL", (m[1], int(m[2]))).fetchone()
    row = row or conn.execute("SELECT task_id AS id FROM task_aliases WHERE ref = ?", (s,)).fetchone()
    if not row:
        raise WatsonError(f"No task {s}")
    return row["id"]


def get_task(conn: sqlite3.Connection, ref: str | int, include_deleted: bool = False) -> dict:
    """A task I may see. Deleted tasks behave as if absent (include_deleted: for sources' tombstones)."""
    from watson.core import users
    task_id = resolve_ref(conn, ref)
    cond, args = users.project_visible("p")
    if not include_deleted:
        cond += " AND t.deleted_at IS NULL"
    row = conn.execute(_SELECT + f" WHERE t.id = ? AND {cond}", (task_id, *args)).fetchone()
    if not row:
        raise WatsonError(f"No task {ref}")
    return _task_dict(row)


def _next_number(conn: sqlite3.Connection, project_id: int) -> int:
    return conn.execute("UPDATE projects SET next_task_number = next_task_number + 1 WHERE id = ?"
                        " RETURNING next_task_number - 1", (project_id,)).fetchone()[0]


def list_tasks(conn: sqlite3.Connection, project: str | int | None = None,
               status: str | list[str] | None = None, include_closed: bool = False,
               due_by: str | None = None, planned_by: str | None = None,
               removed_only: bool = False, search: str | None = None,
               source_id: int | None = None, top_level: bool = False,
               parent: str | int | None = None, tag: str | None = None,
               who: str | None = None) -> list[dict]:
    """Filtered task list, sorted by project priority, task priority, due date.
    Other people's private projects (their Inbox) are left out.
    who="mine": only tasks not assigned to anyone else (unassigned, or assigned to me)."""
    from watson.core import users
    cond, args = users.project_visible("p")
    sql = _SELECT + f" WHERE {cond} AND t.deleted_at IS NULL"
    if project is not None:
        sql, args = _project_filter(conn, sql, args, project)
    if status:
        statuses = [normalize_status(s) for s in ([status] if isinstance(status, str) else status)]
        sql += f" AND t.status IN ({','.join('?' * len(statuses))})"
        args += statuses
    elif not include_closed:
        sql += " AND t.status NOT IN ('done','archived')"
    if due_by:
        sql, args = sql + " AND t.due_date <= ?", [*args, _parse_date(due_by)]
    if planned_by:
        sql, args = sql + " AND t.planned_date <= ?", [*args, _parse_date(planned_by)]
    if removed_only:
        sql += " AND t.removed_from_source = 1"
    if source_id is not None:
        sql, args = sql + " AND t.source_id = ?", [*args, source_id]
    if top_level:
        sql += " AND t.parent_id IS NULL"
    if parent is not None:
        sql, args = sql + " AND t.parent_id = ?", [*args, resolve_ref(conn, parent)]
    if who == "mine":
        cond_who, args_who = mine_condition(conn)
        sql, args = sql + f" AND {cond_who}", [*args, *args_who]
    for t in normalize_tags(tag)[:1]:
        sql, args = sql + " AND EXISTS (SELECT 1 FROM json_each(t.tags) WHERE value = ?)", [*args, t]
    if search:
        sql += " AND (t.title LIKE ? OR t.notes LIKE ? OR t.details LIKE ?)"
        args += [f"%{search}%"] * 3
    tasks = [_task_dict(r) for r in conn.execute(sql, args)]
    tasks.sort(key=sort_key)
    return tasks


def my_first_name(conn: sqlite3.Connection) -> str:
    from watson.core import users
    email = users.acting_user()
    u = users.get(conn, email)
    return ((u["name"] if u and u["name"] else email.split("@")[0]).split() or [""])[0].lower()


def mine_condition(conn: sqlite3.Connection) -> tuple[str, list]:
    """SQL for "mine": not assigned, or the assignee names me ("Awadesh/Sushma" counts)."""
    first = my_first_name(conn)
    return ("(t.assignee IS NULL OR t.assignee = '' OR lower(t.assignee) LIKE ?)", [f"%{first}%"])


def _project_filter(conn, sql: str, args: list, project) -> tuple[str, list]:
    """Narrow to one project (id / slug / name / key) or several (a list of ids: a company)."""
    if isinstance(project, (list, tuple, set)):
        ids = [int(i) for i in project] or [-1]
        return sql + f" AND t.project_id IN ({','.join('?' * len(ids))})", [*args, *ids]
    return sql + " AND t.project_id = ?", [*args, get_project(conn, project)["id"]]


def tags_in_use(conn: sqlite3.Connection, project: str | int | None = None, open_only: bool = False) -> list[dict]:
    """[{tag, n}] over tasks I can see (not archived; open_only: not done either), most used
    first: for suggestions and filters."""
    from watson.core import users
    cond, args = users.project_visible("p")
    closed = "('done', 'archived')" if open_only else "('archived')"
    sql = ("SELECT j.value AS tag, COUNT(*) AS n FROM tasks t JOIN projects p ON p.id = t.project_id,"
           f" json_each(t.tags) j WHERE t.status NOT IN {closed} AND t.deleted_at IS NULL AND {cond}")
    if project is not None:
        sql, args = _project_filter(conn, sql, args, project)
    return [dict(r) for r in conn.execute(sql + " GROUP BY j.value ORDER BY n DESC, tag", args)]


def sort_key(t: dict):
    return (
        PRIORITY_RANK.get(t.get("project_priority") or "low", 3),
        PRIORITY_RANK.get(t["priority"] or "medium", 2),
        t["due_date"] or "9999-12-31",
        t["id"],
    )


def add_task(conn: sqlite3.Connection, actor: Actor, title: str, project: str | int | None = None,
             parent: str | int | None = None, **fields) -> dict:
    """A manual task I add (board, chat or CLI). Everything I pass is mine.
    parent: a task ID; the new task becomes its subtask, in the same project."""
    unknown = set(fields) - EDITABLE_TASK_FIELDS
    if unknown:
        raise WatsonError(f"Unknown task field(s): {', '.join(sorted(unknown))}")
    fields = _normalize(conn, {k: v for k, v in fields.items() if v not in (None, "")})
    fields["title"] = _normalize(conn, {"title": title})["title"]
    if parent not in (None, ""):
        p = get_task(conn, parent)
        if p["parent_id"]:
            raise WatsonError(f"{p['ref']} is itself a subtask; add it to {p['parent_ref']} instead")
        fields["parent_id"], fields["project_id"] = p["id"], p["project_id"]
    elif project not in (None, ""):
        fields["project_id"] = get_project(conn, project)["id"]
    elif not fields.get("project_id"):
        fields["project_id"] = inbox(conn, actor)["id"]
    owned = sorted(f for f in fields if f in USER_OWNED_FIELDS) if actor.is_me else []
    return _insert(conn, actor, fields, owned, auto_detected=False)


def create_source_task(conn: sqlite3.Connection, actor: Actor, *, title: str,
                       project_id: int | None, source_id: int, source_url: str | None,
                       run_id: int | None = None, **fields) -> dict:
    """A task Watson detected in a source. Goes straight onto the list, flagged."""
    fields = _normalize(conn, {k: v for k, v in fields.items() if v not in (None, "")})
    fields.update(title=_normalize(conn, {"title": title})["title"], project_id=project_id,
                  source_id=source_id, source_url=source_url)
    return _insert(conn, actor, fields, [], auto_detected=True, run_id=run_id)


def _insert(conn, actor, fields, owned, auto_detected, run_id=None) -> dict:
    if fields.get("status") == "archived":
        raise WatsonError("New tasks can't start archived")
    ts = now()
    if fields.get("status") == "done":
        fields["completed_at"] = fields.get("completed_at") or ts  # a source may know the real date
    else:
        fields.pop("completed_at", None)
    if "tags" in fields:
        fields["tags"] = json.dumps(fields["tags"])
    fields["logged_on"] = fields.get("logged_on") or today()  # every task gets the day it was logged
    fields.update(user_fields=json.dumps(owned), auto_detected=int(auto_detected),
                  first_seen_at=ts, last_seen_at=ts, created_at=ts, updated_at=ts)
    with transaction(conn):
        if not fields.get("project_id"):
            fields["project_id"] = inbox(conn, actor)["id"]
        fields["number"] = _next_number(conn, fields["project_id"])
        cols = ", ".join(fields)
        cur = conn.execute(f"INSERT INTO tasks ({cols}) VALUES ({','.join('?' * len(fields))})",
                           list(fields.values()))
        logged = {k: [None, json.loads(v) if k == "tags" else v] for k, v in fields.items()
                  if k not in ("user_fields", "first_seen_at", "last_seen_at", "created_at", "updated_at")}
        activity.log(conn, actor, "task", cur.lastrowid, "create", logged, run_id=run_id)
    return get_task(conn, cur.lastrowid)


def update_task(conn: sqlite3.Connection, actor: Actor, ref: str | int, run_id: int | None = None,
                note: str | None = None, completed_on: str | None = None, **changes) -> dict:
    """Apply changes under the ownership rules. Returns {field: (old, new)} actually applied.

    Changes from me mark user-owned fields as mine. Changes from Watson that the
    ownership rules reject are silently dropped (they're expected on every scan).
    completed_on: when a source says the task was finished (YYYY-MM-DD), if this moves it to Done.
    """
    task = get_task(conn, ref)
    allowed = EDITABLE_TASK_FIELDS if actor.is_me else WATSON_UPDATABLE
    unknown = set(changes) - allowed
    if unknown:
        raise WatsonError(f"Can't change {', '.join(sorted(unknown))} on a task")
    changes = _normalize(conn, changes)
    owned = set(task["user_fields"])
    applied = {}
    for field, value in changes.items():
        if task[field] == value or (not actor.is_me and _same_text(task[field], value)):
            continue
        if actor.is_me:
            if field in USER_OWNED_FIELDS:
                owned.add(field)
        elif not watson_may_set(task, field, value):
            continue
        applied[field] = (task[field], value)
    if not applied:
        return {}
    sets = {k: new for k, (_, new) in applied.items()}
    if "status" in sets:
        sets["completed_at"] = (f"{completed_on}T12:00:00Z" if completed_on else now()) if sets["status"] == "done" else (
            task["completed_at"] if sets["status"] == "archived" else None)
    if "tags" in sets:
        sets["tags"] = json.dumps(sets["tags"])
    sets["user_fields"] = json.dumps(sorted(owned))
    sets["updated_at"] = now()
    with transaction(conn):
        if "project_id" in sets:  # new number in the new project; the old ID stays an alias
            conn.execute("INSERT OR IGNORE INTO task_aliases (ref, task_id, created_at)"
                         " VALUES (?,?,?)", (task["ref"], task["id"], now()))
            sets["number"] = _next_number(conn, sets["project_id"])
            if task["parent_id"]:  # a subtask moved on its own becomes a top-level task there
                sets["parent_id"] = None
        conn.execute(f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
                     (*sets.values(), task["id"]))
        action = "archive" if sets.get("status") == "archived" else "update"
        activity.log(conn, actor, "task", task["id"], action, applied, run_id=run_id, note=note)
        if actor.is_me and task["removed_from_source"] and sets.get("status") in ("done", "archived"):
            # I closed it myself: the "removed from source" question is answered.
            reviews.auto_resolve(conn, "removed_from_source", task["id"],
                                 "done" if sets["status"] == "done" else "archive")
    if "project_id" in sets:  # subtasks follow their parent
        for child in conn.execute("SELECT id FROM tasks WHERE parent_id = ?", (task["id"],)).fetchall():
            update_task(conn, actor, child["id"], run_id=run_id, project_id=sets["project_id"])
            with transaction(conn):
                conn.execute("UPDATE tasks SET parent_id = ? WHERE id = ?", (task["id"], child["id"]))
    return applied


def is_deleted(conn: sqlite3.Connection, task_id: int) -> bool:
    """A task I deleted (tombstone): sources leave it alone."""
    r = conn.execute("SELECT deleted_at FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return bool(r and r["deleted_at"])


def delete_task(conn: sqlite3.Connection, actor: Actor, ref: str | int) -> dict:
    """I delete a task (and its subtasks): gone from every list and from Claude. The row
    stays hidden, linked to its source, so the next sync doesn't recreate it."""
    if not actor.is_me:
        raise WatsonError("Only a person can delete tasks")
    task = get_task(conn, ref)
    ids = [task["id"], *(r["id"] for r in conn.execute(
        "SELECT id FROM tasks WHERE parent_id = ? AND deleted_at IS NULL", (task["id"],)))]
    ts = now()
    with transaction(conn):
        for tid in ids:
            conn.execute("UPDATE tasks SET deleted_at = ?, updated_at = ? WHERE id = ?", (ts, ts, tid))
            conn.execute("UPDATE reviews SET status = 'resolved', resolution = 'deleted', resolved_at = ?"
                         " WHERE task_id = ? AND status = 'open'", (ts, tid))
            activity.log(conn, actor, "task", tid, "delete", {"deleted": [None, True]},
                         note=task["title"][:120] if tid == task["id"] else f"subtask of {task['ref']}")
    return task


def restore_task(conn: sqlite3.Connection, actor: Actor, ref: str | int) -> dict:
    """Undo my delete: the task comes back with the subtasks deleted together with it (same
    moment), and the reviews that delete closed open again. Only a person may restore."""
    if not actor.is_me:
        raise WatsonError("Only a person can restore tasks")
    from watson.core import users
    if isinstance(ref, int):
        task_id = ref
    else:
        m = re.fullmatch(r"([A-Z][A-Z0-9]*)-(\d+)", str(ref).strip().upper())
        if not m:
            raise WatsonError(f"{ref!r} isn't a task ID like PE-12")
        row = conn.execute("SELECT t.id FROM tasks t JOIN projects p ON p.id = t.project_id"
                           " WHERE p.key = ? AND t.number = ? AND t.deleted_at IS NOT NULL"
                           " ORDER BY t.deleted_at DESC", (m[1], int(m[2]))).fetchone()
        if not row:
            raise WatsonError(f"No deleted task {ref}")
        task_id = row["id"]
    task = get_task(conn, task_id, include_deleted=True)  # visibility check
    at = conn.execute("SELECT deleted_at FROM tasks WHERE id = ?", (task_id,)).fetchone()["deleted_at"]
    if not at:
        raise WatsonError(f"{task['ref']} isn't deleted")
    ids = [task_id, *(r["id"] for r in conn.execute(
        "SELECT id FROM tasks WHERE parent_id = ? AND deleted_at = ?", (task_id, at)))]
    ts = now()
    with transaction(conn):
        for tid in ids:
            conn.execute("UPDATE tasks SET deleted_at = NULL, updated_at = ? WHERE id = ?", (ts, tid))
            conn.execute("UPDATE reviews SET status = 'open', resolution = NULL, resolved_at = NULL"
                         " WHERE task_id = ? AND resolution = 'deleted' AND resolved_at = ?", (tid, at))
            activity.log(conn, actor, "task", tid, "restore", {"deleted": [True, None]},
                         note="undo delete" if tid == task_id else f"subtask of {task['ref']}")
    return get_task(conn, task_id)


def merge_tasks(conn: sqlite3.Connection, actor: Actor, keep: str | int, dup: str | int) -> dict:
    """Fold `dup` into `keep` (the same work, recorded twice): dup's source links move to
    keep (where keep has none for that source yet), so sources keep matching their item
    to keep; dup is archived ("merged into ..."), never deleted; open duplicate reviews
    between them are resolved. Returns keep."""
    k, d = get_task(conn, keep), get_task(conn, dup)
    if k["id"] == d["id"]:
        raise WatsonError("Can't merge a task into itself")
    with transaction(conn):
        for link in conn.execute("SELECT id, source_id FROM task_links WHERE task_id = ?", (d["id"],)).fetchall():
            if not conn.execute("SELECT 1 FROM task_links WHERE task_id = ? AND source_id = ?",
                                (k["id"], link["source_id"])).fetchone():
                conn.execute("UPDATE task_links SET task_id = ? WHERE id = ?", (k["id"], link["id"]))
        conn.execute("UPDATE tasks SET parent_id = ? WHERE parent_id = ?",
                     (None if k["parent_id"] else k["id"], d["id"]))
        if d["status"] != "archived":
            update_task(conn, actor, d["id"], status="archived", note=f"merged into {k['ref']}")
        ts = now()
        conn.execute("UPDATE reviews SET status = 'resolved', resolution = 'merge', resolved_at = ?"
                     " WHERE status = 'open' AND kind = 'possible_duplicate' AND ("
                     " (task_id = ? AND json_extract(payload, '$.other_task_id') = ?) OR"
                     " (task_id = ? AND json_extract(payload, '$.other_task_id') = ?))",
                     (ts, d["id"], k["id"], k["id"], d["id"]))
        activity.log(conn, actor, "task", k["id"], "merge", {"merged_from": [None, d["id"]]},
                     note=f"{d['ref']}: {d['title'][:100]}")
    return get_task(conn, k["id"])


def set_parent(conn: sqlite3.Connection, actor: Actor, ref: str | int, parent: str | int | None) -> dict:
    """Make `ref` a subtask of `parent` (a step of that work), or top-level again with None.
    Subtasks are one level deep and live in the parent's project: a task from another
    project moves there first (new ID, old one kept); its own subtasks move up to `parent`."""
    task = get_task(conn, ref)
    if parent in (None, ""):
        if task["parent_id"]:
            with transaction(conn):
                conn.execute("UPDATE tasks SET parent_id = NULL, updated_at = ? WHERE id = ?", (now(), task["id"]))
                activity.log(conn, actor, "task", task["id"], "update", {"parent_id": [task["parent_id"], None]})
        return get_task(conn, task["id"])
    p = get_task(conn, parent)
    if p["parent_id"]:
        p = get_task(conn, p["parent_id"])
    if p["id"] == task["id"]:
        raise WatsonError("A task can't be its own subtask")
    if task["project_id"] != p["project_id"]:
        update_task(conn, actor, task["id"], project_id=p["project_id"])
        task = get_task(conn, task["id"])
    with transaction(conn):
        conn.execute("UPDATE tasks SET parent_id = ?, updated_at = ? WHERE parent_id = ?", (p["id"], now(), task["id"]))
        conn.execute("UPDATE tasks SET parent_id = ?, updated_at = ? WHERE id = ?", (p["id"], now(), task["id"]))
        activity.log(conn, actor, "task", task["id"], "update", {"parent_id": [task["parent_id"], p["id"]]},
                     note=f"subtask of {p['ref']}")
    return get_task(conn, task["id"])


def _same_text(a, b) -> bool:
    """Ignore case/whitespace-only differences from AI re-reads of the same source."""
    return (isinstance(a, str) and isinstance(b, str)
            and " ".join(a.lower().split()) == " ".join(b.lower().split()))


def auto_archive(conn: sqlite3.Connection, days: int) -> list[str]:
    """Archive tasks that have been Done for `days`+ days (from when they were marked
    done). My standing rule, so Watson may do this one archive without asking."""
    if days <= 0:
        return []
    actor = Actor("watson", "auto-archive")
    rows = conn.execute("SELECT id FROM tasks WHERE status = 'done' AND deleted_at IS NULL AND completed_at IS NOT NULL"
                        " AND completed_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
                        (f"-{int(days)} days",)).fetchall()
    archived = []
    for r in rows:
        task = get_task(conn, r["id"])
        with transaction(conn):
            conn.execute("UPDATE tasks SET status = 'archived', updated_at = ? WHERE id = ?", (now(), task["id"]))
            activity.log(conn, actor, "task", task["id"], "archive", {"status": ["done", "archived"]},
                         note=f"done for {days}+ days")
        archived.append(task["ref"])
    return archived


def touch_seen(conn: sqlite3.Connection, task_id: int) -> None:
    """Source still shows the task: bump last_seen (not logged; it changes every scan)."""
    conn.execute("UPDATE tasks SET last_seen_at = ? WHERE id = ?", (now(), task_id))


def mark_removed_from_source(conn: sqlite3.Connection, actor: Actor, task_id: int,
                             run_id: int | None = None, detail: dict | None = None) -> None:
    """The source no longer shows this task. Never delete: flag it and ask me
    (Mark done / Keep / Archive). A task already Done is only flagged."""
    task = get_task(conn, task_id)
    if task["removed_from_source"] or task["status"] == "archived":
        return
    ask = task["status"] != "done"
    with transaction(conn):
        conn.execute("UPDATE tasks SET removed_from_source = 1, updated_at = ? WHERE id = ?",
                     (now(), task_id))
        activity.log(conn, actor, "task", task_id, "removed_from_source",
                     {"removed_from_source": [False, True]}, run_id=run_id)
        if ask:
            reviews.open_review(conn, "removed_from_source", task_id=task_id,
                                source_id=task["source_id"], payload=detail or {})


def mark_back_in_source(conn: sqlite3.Connection, actor: Actor, task_id: int,
                        run_id: int | None = None) -> None:
    """A task flagged as removed has reappeared in its source."""
    with transaction(conn):
        conn.execute("UPDATE tasks SET removed_from_source = 0, updated_at = ? WHERE id = ?",
                     (now(), task_id))
        activity.log(conn, actor, "task", task_id, "back_in_source",
                     {"removed_from_source": [True, False]}, run_id=run_id)
        reviews.auto_resolve(conn, "removed_from_source", task_id, "reappeared in source")
