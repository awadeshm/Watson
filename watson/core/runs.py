"""Run log: every sync / AI run is recorded, with its error if it failed."""
import sqlite3

from watson.db import now, transaction


def start(conn: sqlite3.Connection, kind: str, source_id: int | None = None,
          trigger: str = "manual") -> int:
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO runs (kind, source_id, trigger, started_at) VALUES (?,?,?,?)",
            (kind, source_id, trigger, now()),
        )
    return cur.lastrowid


def finish(conn: sqlite3.Connection, run_id: int, status: str, summary: str | None = None,
           error: str | None = None) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE runs SET finished_at = ?, status = ?, summary = ?, error = ? WHERE id = ?",
            (now(), status, summary, error, run_id),
        )


def recent(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]
