"""Time-based views shared by the board (Today / This week) and MCP tools."""
import sqlite3
from datetime import date, timedelta

from watson.core import tasks
from watson.core.projects import list_sources
from watson.db import today


def agenda(conn: sqlite3.Connection, days: int = 7, project_id: int | None = None) -> dict:
    """Open work bucketed by urgency. Each task appears once, in its most urgent bucket."""
    t = today()
    week_end = (date.fromisoformat(t) + timedelta(days=days - 1)).isoformat()
    open_tasks = tasks.list_tasks(conn, project=project_id)
    buckets = {"overdue": [], "due_today": [], "in_progress": [], "this_week": []}
    for task in open_tasks:
        due, planned = task["due_date"], task["planned_date"]
        if task["overdue"]:
            buckets["overdue"].append(task)
        elif due == t or (planned and planned <= t):
            buckets["due_today"].append(task)
        elif task["status"] == "in_progress":
            buckets["in_progress"].append(task)
        elif (due and due <= week_end) or (planned and planned <= week_end):
            buckets["this_week"].append(task)
    for b in ("overdue", "this_week"):
        buckets[b].sort(key=lambda x: (min(filter(None, [x["due_date"], x["planned_date"]])),
                                       *tasks.sort_key(x)))
    return {"today": t, "week_end": week_end, **buckets,
            "blocked": [x for x in open_tasks if x["status"] == "blocked"]}


def health(conn: sqlite3.Connection) -> list[dict]:
    """Sources whose last run failed: shown on the board and in the morning overview."""
    from watson.core import users
    from watson.core.projects import list_projects
    who = users.current()
    mine = None if who is None or users.is_owner(who) else {p["id"] for p in list_projects(conn)}
    return [{"source": s["name"], "kind": s["kind"], "error": s["last_error"],
             "last_success_at": s["last_success_at"], "last_run_at": s["last_run_at"]}
            for s in list_sources(conn, enabled_only=True) if s["last_error"]
            and (mine is None or s["project_id"] in mine or s.get("owner") == who)]
