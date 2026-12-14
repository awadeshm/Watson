"""Inbox triage: the acting person's Inbox (tasks without a project, plus everything
waiting for my decision: the review queue), and AI suggestions for which project each
task or unclear item belongs to. Moving a task is a normal tasks.update_task(project_id=...);
moving an unclear item is reviews.set_project (it's added there when I click Add as mine)."""
import sqlite3

from watson import ai
from watson.core import projects, reviews, tasks, users
from watson.model import PROJECT_TYPES

SUGGEST_SCHEMA = {
    "type": "object",
    "properties": {"suggestions": {"type": "array", "items": {"type": "object", "properties": {
        "ref": {"type": "string"},
        "project_key": {"type": ["string", "null"]},
        "confidence": {"type": "number"},
        "reason": {"type": "string"}},
        "required": ["ref", "project_key", "confidence", "reason"]}}},
    "required": ["suggestions"],
}


def _inbox_id(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM projects WHERE is_inbox = 1 AND owner IS ?",
                       (users.acting_user() or None,)).fetchone()
    return row["id"] if row else None


def count(conn: sqlite3.Connection) -> int:
    """Open tasks in my Inbox (for the nav badge). Never creates the Inbox."""
    pid = _inbox_id(conn)
    return len(tasks.list_tasks(conn, project=pid)) if pid else 0


def open_tasks(conn: sqlite3.Connection) -> list[dict]:
    pid = _inbox_id(conn)
    return tasks.list_tasks(conn, project=pid) if pid else []


def targets(conn: sqlite3.Connection) -> list[dict]:
    """Projects a task can move to: the ones I can see, minus Inboxes and archived ones."""
    return [p for p in projects.list_projects(conn) if not p["is_inbox"]]


def unsorted_items(conn: sqlite3.Connection) -> list[dict]:
    """Unclear items (meeting / WhatsApp) not yet in a real project, as suggestion input (ref R<id>)."""
    return [{"ref": f"R{r['id']}", "title": r["payload"]["title"], "details": r["payload"].get("details") or "",
             "source_name": r["payload"].get("meeting_title") or r["payload"].get("chat")}
            for r in reviews.list_reviews(conn) if r["kind"] in reviews.ITEM_KINDS
            and (r["project_id"] is None or r["project_is_inbox"])]


def suggest(conn: sqlite3.Connection, limit: int = 60) -> dict[str, dict]:
    """AI: ref -> {key, confidence, reason} for my open Inbox tasks and unsorted review items
    (R<id>), only confident picks."""
    items = (open_tasks(conn) + unsorted_items(conn))[:limit]
    if not items:
        return {}
    projs = targets(conn)
    keys = {p["key"] for p in projs}
    lines = "\n".join(f"- {p['key']}: {p['name']} ({PROJECT_TYPES[p['type']]})"
                      + (f"; company {p['company_name']}" + (" (general: company-level work, sales, admin)"
                         if p.get("is_general") else "") if p.get("company_name") else "")
                      + (f"; site {p['url']}" if p.get("url") else "")
                      + (f"; context: {p['context'][:300]}" if p["context"] else "") for p in projs)
    task_lines = "\n".join(f"- {t['ref']}: {t['title']}" + (f" — {t['details'][:200]}" if t["details"] else "")
                           + (f" (from {t['source_name']})" if t.get("source_name") else "") for t in items)
    out = ai.ask_json(f"""Sort tasks from a personal Inbox into projects.

Projects (key: name, type, context):
{lines}

Inbox tasks:
{task_lines}

For each task give the project_key it most likely belongs to, judged from clients, products,
people and topics named in the task, its details and the meeting it came from. Use null when
nothing fits well (personal errands, general admin). confidence 0-1. reason: a few words.""",
                      SUGGEST_SCHEMA, timeout=240)
    return {s["ref"]: {"key": s["project_key"], "confidence": s["confidence"], "reason": s["reason"]}
            for s in out["suggestions"] if s["project_key"] in keys and s["confidence"] >= 0.5}
