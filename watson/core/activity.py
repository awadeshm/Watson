"""Activity log: who changed what (me or Watson), through which interface."""
import json
import sqlite3

from watson.db import now
from watson.model import Actor


def log(conn: sqlite3.Connection, actor: Actor, entity: str, entity_id: int, action: str,
        changes: dict | None = None, run_id: int | None = None, note: str | None = None) -> None:
    conn.execute(
        "INSERT INTO activity (at, actor, via, entity, entity_id, action, changes, run_id, note)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (now(), actor.kind, actor.via, entity, entity_id, action,
         json.dumps(changes or {}, default=str), run_id, note),
    )


def recent(conn: sqlite3.Connection, entity: str | None = None, entity_id: int | None = None,
           limit: int = 50) -> list[dict]:
    sql, args = "SELECT * FROM activity", []
    if entity:
        sql += " WHERE entity = ?" + (" AND entity_id = ?" if entity_id is not None else "")
        args = [entity] + ([entity_id] if entity_id is not None else [])
    sql += " ORDER BY id DESC LIMIT ?"
    rows = conn.execute(sql, [*args, limit]).fetchall()
    return [{**dict(r), "changes": json.loads(r["changes"])} for r in rows]
