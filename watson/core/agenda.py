"""Time-based views shared by the board (Today / This week) and MCP tools."""
import os
import sqlite3
from datetime import date, timedelta

from watson.core import tasks
from watson.core.projects import list_sources
from watson.db import today


def agenda(conn: sqlite3.Connection, days: int = 7, project_id: int | None = None, who: str | None = None) -> dict:
    """Open work bucketed by urgency. Each task appears once, in its most urgent bucket."""
    t = today()
    week_end = (date.fromisoformat(t) + timedelta(days=days - 1)).isoformat()
    open_tasks = tasks.list_tasks(conn, project=project_id, who=who)
    buckets = {"overdue": [], "due_today": [], "in_progress": [], "this_week": []}
    for task in open_tasks:
        due, planned = task["due_date"], task["planned_date"]
        if task["overdue"]:
            buckets["overdue"].append(task)
        elif due == t or (planned and planned <= t):
            buckets["due_today"].append(task)
        elif task["status"] in ("in_progress", "to_deploy"):
            buckets["in_progress"].append(task)
        elif (due and due <= week_end) or (planned and planned <= week_end):
            buckets["this_week"].append(task)
    for b in ("overdue", "this_week"):
        buckets[b].sort(key=lambda x: (min(filter(None, [x["due_date"], x["planned_date"]])),
                                       *tasks.sort_key(x)))
    return {"today": t, "week_end": week_end, **buckets,
            "blocked": [x for x in open_tasks if x["status"] == "blocked"]}


TOKEN_DAYS, TOKEN_WARN_DAYS = 365, 30


def claude_token() -> dict:
    """Watson's AI runs on CLAUDE_CODE_OAUTH_TOKEN (claude setup-token, about a year).
    WATSON_CLAUDE_TOKEN_DATE (YYYY-MM-DD, in .env) is when it was made. `warn` from
    30 days before it expires: Settings → General and a banner remind me to renew."""
    since = os.environ.get("WATSON_CLAUDE_TOKEN_DATE") or None
    out = {"set": bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")), "since": since, "expires": None, "days_left": None}
    try:
        expires = date.fromisoformat(since) + timedelta(days=TOKEN_DAYS)
        out.update(expires=expires.isoformat(), days_left=(expires - date.fromisoformat(today())).days)
    except (TypeError, ValueError):
        pass
    out["warn"] = not out["set"] or (out["days_left"] is not None and out["days_left"] <= TOKEN_WARN_DAYS)
    return out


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
