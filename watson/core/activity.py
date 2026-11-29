"""Activity log: who changed what (a person or Watson), through which interface.

`user` is the person: the current user for my/their own changes, the owner for
automated (watson) ones."""
import json
import sqlite3

from watson.db import now
from watson.model import Actor


def log(conn: sqlite3.Connection, actor: Actor, entity: str, entity_id: int, action: str,
        changes: dict | None = None, run_id: int | None = None, note: str | None = None) -> None:
    from watson.core import users
    user = (users.current() if actor.is_me else None) or users.owner_email() or None
    conn.execute(
        "INSERT INTO activity (at, actor, via, entity, entity_id, action, changes, run_id, note, user)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (now(), actor.kind, actor.via, entity, entity_id, action,
         json.dumps(changes or {}, default=str), run_id, note, user),
    )


def recent(conn: sqlite3.Connection, entity: str | None = None, entity_id: int | None = None,
           limit: int = 50) -> list[dict]:
    """Newest first, without changes to other people's private data (their Inbox
    tasks, meetings and reviews)."""
    from watson.core import users
    sql, args = "SELECT * FROM activity a WHERE 1=1", []
    if entity:
        sql += " AND entity = ?" + (" AND entity_id = ?" if entity_id is not None else "")
        args = [entity] + ([entity_id] if entity_id is not None else [])
    who = users.current()
    if who is not None:
        sql += (" AND NOT (entity = 'task' AND entity_id IN (SELECT t.id FROM tasks t JOIN projects p"
                "   ON p.id = t.project_id WHERE p.owner IS NOT NULL AND p.owner != ?))"
                " AND NOT (entity = 'project' AND entity_id IN (SELECT id FROM projects"
                "   WHERE owner IS NOT NULL AND owner != ?))"
                " AND NOT (entity = 'meeting' AND entity_id IN (SELECT id FROM meetings"
                "   WHERE owner IS NOT NULL AND owner != ?))"
                " AND NOT (entity = 'review' AND entity_id IN (SELECT r.id FROM reviews r"
                "   LEFT JOIN tasks t ON t.id = r.task_id LEFT JOIN projects p ON p.id = t.project_id"
                "   WHERE (r.user IS NOT NULL AND r.user != ?) OR (p.owner IS NOT NULL AND p.owner != ?)))")
        args += [who] * 5
        if not users.is_owner(who):  # people admin and others' connectors are the owner's business
            sql, args = sql + " AND NOT (entity IN ('user', 'oauth_client') AND COALESCE(user, '') != ?)", [*args, who]
    sql += " ORDER BY id DESC LIMIT ?"
    rows = conn.execute(sql, [*args, limit]).fetchall()
    return [{**dict(r), "changes": json.loads(r["changes"])} for r in rows]
