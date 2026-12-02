"""Needs review queue: decisions Watson leaves to me.

Kinds:
  removed_from_source  a task vanished from its source -> Archive or Keep
  confirm_task_files   AI picked task files in a repo without TASKS.md -> Confirm
  possible_duplicate   AI unsure whether two items are the same task
"""
import json
import sqlite3

from watson.core import WatsonError, activity
from watson.db import now, transaction
from watson.model import Actor


def open_review(conn: sqlite3.Connection, kind: str, task_id: int | None = None,
                source_id: int | None = None, payload: dict | None = None) -> int:
    """Open a review unless one is already open for the same thing; then refresh its payload
    (e.g. the AI now proposes different task files)."""
    existing = conn.execute(
        "SELECT id FROM reviews WHERE status = 'open' AND kind = ?"
        " AND task_id IS ? AND source_id IS ?",
        (kind, task_id, source_id),
    ).fetchone()
    if existing:
        if payload is not None:
            with transaction(conn):
                conn.execute("UPDATE reviews SET payload = ? WHERE id = ?", (json.dumps(payload), existing["id"]))
        return existing["id"]
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO reviews (kind, task_id, source_id, payload, created_at) VALUES (?,?,?,?,?)",
            (kind, task_id, source_id, json.dumps(payload or {}), now()),
        )
    return cur.lastrowid


def _visible_sql() -> tuple[str, list]:
    """Reviews meant for someone else (r.user), or about a project I can't see, are hidden."""
    from watson.core import users
    who = users.current()
    if who is None:
        return "1=1", []
    cond, args = users.project_visible("p")
    return f"(r.user IS NULL OR r.user = ?) AND (p.id IS NULL OR {cond})", [who, *args]


def list_reviews(conn: sqlite3.Connection, status: str = "open") -> list[dict]:
    cond, args = _visible_sql()
    rows = conn.execute(
        "SELECT r.*, t.title AS task_title, t.status AS task_status, t.source_url,"
        " pt.key || '-' || t.number AS task_ref,"
        " p.name AS project_name, s.name AS source_name"
        " FROM reviews r LEFT JOIN tasks t ON t.id = r.task_id"
        " LEFT JOIN projects pt ON pt.id = t.project_id"
        " LEFT JOIN projects p ON p.id = COALESCE(t.project_id,"
        "   (SELECT project_id FROM sources WHERE id = r.source_id))"
        " LEFT JOIN sources s ON s.id = r.source_id"
        f" WHERE r.status = ? AND {cond} ORDER BY r.id",
        (status, *args),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        out.append(d)
    return out


def get_review(conn: sqlite3.Connection, review_id: int) -> dict:
    cond, args = _visible_sql()
    row = conn.execute(f"SELECT r.* FROM reviews r LEFT JOIN tasks t ON t.id = r.task_id"
                       " LEFT JOIN projects p ON p.id = COALESCE(t.project_id,"
                       "   (SELECT project_id FROM sources WHERE id = r.source_id))"
                       f" WHERE r.id = ? AND {cond}",
                       (review_id, *args)).fetchone()
    if not row:
        raise WatsonError(f"No review item {review_id}")
    return {**dict(row), "payload": json.loads(row["payload"])}


def resolve(conn: sqlite3.Connection, actor: Actor, review_id: int, decision: str) -> dict:
    """Apply my decision on a review item.

    removed_from_source: 'done' (task -> Done), 'archive' (-> Archived) or 'keep'
                         (stays open, as a manual task)
    confirm_task_files:  'confirm' (store the file list) or 'reject'
    possible_duplicate:  'merge' or 'keep'
    meeting_item:        'add' (create the task, deduped) or 'skip' (owner was unclear)
    whatsapp_item:       the same, for an item from a WhatsApp chat
    """
    from watson.core import tasks  # circular: tasks opens reviews

    review = get_review(conn, review_id)
    if review["status"] != "open":
        raise WatsonError(f"Review item {review_id} is already resolved ({review['resolution']})")
    valid = {"removed_from_source": {"done", "archive", "keep"},
             "confirm_task_files": {"confirm", "reject"},
             "possible_duplicate": {"merge", "keep"},
             "meeting_item": {"add", "skip"}, "whatsapp_item": {"add", "skip"}}.get(review["kind"], {"dismiss"})
    if decision not in valid:
        raise WatsonError(f"For {review['kind']} choose one of: {', '.join(sorted(valid))}")
    with transaction(conn):
        if review["kind"] == "removed_from_source" and decision in ("done", "archive"):
            tasks.update_task(conn, actor, review["task_id"], status="done" if decision == "done" else "archived",
                              note=f"{'marked done' if decision == 'done' else 'archived'} from Needs review")
        elif review["kind"] == "confirm_task_files":
            from watson.sources import registry
            registry.resolve_review(conn, actor, review, decision)
        elif review["kind"] == "possible_duplicate":
            from watson.sources import matching
            matching.resolve_duplicate(conn, actor, review, decision)
        elif review["kind"] == "meeting_item":
            from watson.sources import meetings
            meetings.resolve_item(conn, actor, review, decision)
        elif review["kind"] == "whatsapp_item":
            from watson.sources import whatsapp
            whatsapp.resolve_item(conn, actor, review, decision)
        conn.execute("UPDATE reviews SET status = 'resolved', resolution = ?, resolved_at = ?"
                     " WHERE id = ?", (decision, now(), review_id))
        activity.log(conn, actor, "review", review_id, "resolve",
                     {"resolution": [None, decision]}, note=review["kind"])
    return get_review(conn, review_id)


def approve_archive(conn: sqlite3.Connection, actor: Actor, task_ref_or_id: str | int) -> dict:
    """Archive a task that's waiting in Needs review (the MCP approve_archive tool)."""
    from watson.core import tasks

    task = tasks.get_task(conn, task_ref_or_id)
    row = conn.execute("SELECT id FROM reviews WHERE status = 'open' AND kind = 'removed_from_source'"
                       " AND task_id = ?", (task["id"],)).fetchone()
    if not row:
        raise WatsonError(f"{task['ref']} isn't waiting for archive approval")
    return resolve(conn, actor, row["id"], "archive")


def auto_resolve_source(conn: sqlite3.Connection, kind: str, source_id: int, resolution: str) -> None:
    """Close an open source-level review that no longer needs me."""
    with transaction(conn):
        conn.execute("UPDATE reviews SET status = 'resolved', resolution = ?, resolved_at = ?"
                     " WHERE status = 'open' AND kind = ? AND source_id = ?",
                     (resolution, now(), kind, source_id))


def auto_resolve(conn: sqlite3.Connection, kind: str, task_id: int, resolution: str) -> None:
    conn.execute("UPDATE reviews SET status = 'resolved', resolution = ?, resolved_at = ?"
                 " WHERE status = 'open' AND kind = ? AND task_id = ?",
                 (resolution, now(), kind, task_id))
