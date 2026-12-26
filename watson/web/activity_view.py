"""Readable Activity page entries from the raw activity log."""
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from watson import config
from watson.core import activity, runs
from watson.model import PRIORITIES, PROJECT_TYPES, STATUSES

IST = config.TZ
LABELS = {"status": "status", "priority": "priority", "due_date": "due", "planned_date": "planned",
          "title": "title", "notes": "notes", "blocked_reason": "blocked by", "effort_hours": "effort",
          "project_id": "project", "key": "key", "url": "website", "type": "type", "name": "name",
          "context": "context", "locator": "repo", "resolution": "decision", "task_files": "task files",
          "client": "client", "email": "signed in as", "member": "with"}
NOISE = {"source_url", "details", "source_id", "auto_detected", "number", "user_fields", "removed_from_source"}
ACTIONS = {"create": "added", "update": "changed", "archive": "archived", "link": "linked a repo",
           "removed_from_source": "removed from its source", "back_in_source": "back in its source",
           "resolve": "decided a review", "authorize": "connected", "revoke": "disconnected",
           "task_files_confirm": "confirmed task files", "task_files_reject": "rejected task files",
           "task_files_set": "set task files",
           "share": "shared", "unshare": "unshared", "docs_on": "turned docs on", "docs_off": "turned docs off",
           "restore_version": "restored an older version of", "delete": "deleted", "restore": "restored"}


def _local(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=ZoneInfo("UTC")).astimezone(IST)


def _value(field: str, v, projects: dict) -> str:
    if v in (None, "", []):
        return "–"
    if field == "status":
        return STATUSES.get(v, v)
    if field == "priority":
        return PRIORITIES.get(v, v)
    if field == "type":
        return PROJECT_TYPES.get(v, v)
    if field == "project_id":
        return projects.get(v, str(v))
    if isinstance(v, list):
        v = ", ".join(map(str, v))
    s = str(v).replace("\n", " ")
    return s if len(s) <= 70 else s[:67] + "…"


def _changes(a: dict, projects: dict) -> tuple[list[dict], bool]:
    """-> ([{label, old, new}], minor). minor = only source bookkeeping changed."""
    out, noisy = [], False
    for field, v in (a["changes"] or {}).items():
        if field in NOISE:
            noisy = True
            continue
        old, new = (v if isinstance(v, list) and len(v) == 2 else (None, v))
        if a["action"] == "create" and field not in ("title", "status", "priority", "due_date", "project_id",
                                                      "name", "key", "type", "url"):
            continue
        out.append({"label": LABELS.get(field, field.replace("_", " ")),
                    "old": None if a["action"] == "create" or old is None else _value(field, old, projects),
                    "new": _value(field, new, projects)})
    return out, (noisy and not out and a["action"] == "update")


def entries(conn: sqlite3.Connection, show_minor: bool = False, limit: int = 120) -> tuple[list, int]:
    """Activity grouped by IST day: [(day label, [entry])], and how many minor ones were hidden."""
    tasks = {r["id"]: (f"{r['key']}-{r['number']}", r["title"]) for r in conn.execute(
        "SELECT t.id, t.title, t.number, p.key FROM tasks t JOIN projects p ON p.id = t.project_id")}
    projects = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM projects")}
    sources = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM sources")}
    groups, hidden, shown = {}, 0, 0
    for a in activity.recent(conn, limit=limit * 4):
        changes, minor = _changes(a, projects)
        if minor and not show_minor:
            hidden += 1
            continue
        if shown >= limit:
            break
        shown += 1
        e = {"actor": a["actor"], "user": a["user"], "via": a["via"], "action": ACTIONS.get(a["action"], a["action"].replace("_", " ")),
             "changes": changes, "minor": minor, "note": a["note"], "time": _local(a["at"]).strftime("%H:%M")}
        if a["entity"] == "task" and a["entity_id"] in tasks:
            e["ref"], e["title"] = tasks[a["entity_id"]]
            e["href"] = f"/tasks/{e['ref']}"
        elif a["entity"] == "project":
            e["title"] = projects.get(a["entity_id"], "a project")
            e["kind"] = "project"
        elif a["entity"] == "source":
            e["title"] = sources.get(a["entity_id"], "a repo")
            e["kind"] = "repo"
        elif a["entity"] == "meeting":
            row = conn.execute("SELECT title FROM meetings WHERE id = ?", (a["entity_id"],)).fetchone()
            e["title"], e["kind"], e["href"] = (row["title"] if row else "a meeting"), "meeting", f"/meetings/{a['entity_id']}"
            e["ref"] = ""
        elif a["entity"] == "doc":
            row = conn.execute("SELECT title, deleted_at FROM docs WHERE id = ?", (a["entity_id"],)).fetchone()
            e["title"], e["kind"], e["ref"] = (row["title"] if row else "a page"), "page", ""
            if row and not row["deleted_at"]:
                e["href"] = f"/docs/{a['entity_id']}"
        elif a["entity"] == "oauth_client":
            e["title"] = (a["changes"] or {}).get("client") or "Claude"
            e["kind"] = "connector"
            e["changes"] = []
        else:
            e["title"] = f"{a['entity']} {a['entity_id']}"
            e["kind"] = a["entity"]
        day = _local(a["at"]).date()
        groups.setdefault(day, []).append(e)
    today = datetime.now(IST).date()
    labelled = [("Today" if d == today else "Yesterday" if (today - d).days == 1 else d.strftime("%a %-d %b"), es)
                for d, es in groups.items()]
    return labelled, hidden


def sync_runs(conn: sqlite3.Connection, limit: int = 25) -> dict:
    """Runs that did something (ok/error), plus when repos were last checked with no changes."""
    sources = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM sources")}
    last = conn.execute("SELECT MAX(started_at) AS at, COUNT(DISTINCT source_id) AS n FROM runs"
                        " WHERE status = 'skipped' AND started_at >= datetime('now', '-30 minutes')").fetchone()
    rows = conn.execute("SELECT * FROM runs WHERE status != 'skipped' ORDER BY id DESC LIMIT ?",
                        (limit,)).fetchall()
    items = [{**dict(r), "source": sources.get(r["source_id"], "all sources"),
              "when": _local(r["started_at"]).strftime("%-d %b %H:%M")} for r in rows]
    checked = _local(last["at"].replace(" ", "T") + ("" if last["at"].endswith("Z") else "Z")).strftime("%H:%M") \
        if last["at"] else None
    return {"items": items, "checked": checked, "checked_n": last["n"]}
