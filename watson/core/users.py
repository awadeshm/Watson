"""People who use Watson, and who is acting right now.

- The owner (WATSON_OWNER_EMAIL) runs Watson: Settings, Google accounts, users.
  Members (added in Settings, or seeded from WATSON_BOARD_USERS) use the board
  and their own Claude connector.
- The current user is a context variable set per request by web/auth.py (Access
  JWT on the board, the OAuth grant's email on /mcp). Core functions read it to
  record who changed what and to hide other people's private data (their Inbox,
  their meetings). No current user = the system (scheduler, CLI): sees
  everything, and is recorded as the owner.
"""
import os
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar

from watson.core import WatsonError
from watson.db import now, transaction

_CURRENT: ContextVar[str | None] = ContextVar("watson_user", default=None)


def owner_email() -> str:
    return os.environ.get("WATSON_OWNER_EMAIL", "").strip().lower()


def current() -> str | None:
    """The person acting (lower-case email), or None for the system."""
    return _CURRENT.get()


def acting_user() -> str:
    """Whose data an action uses (their Inbox, their meetings): the current person, else the owner."""
    return _CURRENT.get() or owner_email()


def set_current(email: str | None):
    return _CURRENT.set(email.lower() if email else None)


def reset(token) -> None:
    _CURRENT.reset(token)


@contextmanager
def acting(email: str | None):
    token = set_current(email)
    try:
        yield
    finally:
        reset(token)


def visible(owner_col: str) -> tuple[str, list]:
    """SQL condition (with args) for rows the current person may see, by an owner column."""
    who = current()
    if who is None:
        return "1=1", []
    return f"({owner_col} IS NULL OR {owner_col} = ?)", [who]


def project_visible(alias: str) -> tuple[str, list]:
    """SQL condition (with args) for projects (table alias) the current person may see:
    the system and the owner see every shared project, members the ones enabled
    for them and every project of their companies; everyone sees their own private Inbox and nobody else's."""
    who = current()
    if who is None:
        return "1=1", []
    if is_owner(who):
        return f"({alias}.owner IS NULL OR {alias}.owner = ?)", [who]
    # IFNULL: keep the result strictly true/false, so NOT (...) works for shared projects.
    return (f"(IFNULL({alias}.owner = ?, 0) OR ({alias}.owner IS NULL AND ({alias}.id IN"
            f" (SELECT project_id FROM project_members WHERE email = ?) OR IFNULL({alias}.company_id IN"
            f" (SELECT company_id FROM company_members WHERE email = ?), 0))))", [who, who, who])


def project_access(conn: sqlite3.Connection, email: str) -> set[int]:
    """Shared project ids enabled for a member."""
    return {r["project_id"] for r in conn.execute("SELECT project_id FROM project_members WHERE email = ?",
                                                   (email.lower(),))}


def set_project_access(conn: sqlite3.Connection, actor, email: str, project_id: int, enabled: bool) -> None:
    from watson.core import activity
    u = get(conn, email)
    if not u:
        raise WatsonError(f"No user {email}")
    if u["role"] == "owner":
        raise WatsonError("The owner sees every project")
    p = conn.execute("SELECT id, owner FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not p or p["owner"]:
        raise WatsonError("Only shared projects can be enabled for people")
    with transaction(conn):
        if enabled:
            conn.execute("INSERT OR IGNORE INTO project_members (project_id, email, added_at) VALUES (?,?,?)",
                         (project_id, u["email"], now()))
        else:
            conn.execute("DELETE FROM project_members WHERE project_id = ? AND email = ?", (project_id, u["email"]))
        activity.log(conn, actor, "project", project_id, "share" if enabled else "unshare",
                     {"member": [None, u["email"]] if enabled else [u["email"], None]})


def _default_name(email: str) -> str:
    return email.split("@")[0].replace(".", " ").title()


def seed(conn: sqlite3.Connection) -> None:
    """Make sure the owner (and WATSON_BOARD_USERS) exist, and give ownerless
    personal data (the original Inbox, Google accounts, meetings) to the owner."""
    owner = owner_email()
    if not owner:
        return
    with transaction(conn):
        conn.execute("INSERT OR IGNORE INTO users (email, name, role, added_at) VALUES (?,?,?,?)",
                     (owner, os.environ.get("WATSON_OWNER_NAME") or _default_name(owner), "owner", now()))
        conn.execute("UPDATE users SET role = 'owner' WHERE email = ?", (owner,))
        for e in os.environ.get("WATSON_BOARD_USERS", "").split(","):
            if e.strip() and e.strip().lower() != owner:
                conn.execute("INSERT OR IGNORE INTO users (email, name, role, added_at) VALUES (?,?,?,?)",
                             (e.strip().lower(), _default_name(e.strip()), "member", now()))
        conn.execute("UPDATE projects SET owner = ? WHERE is_inbox = 1 AND owner IS NULL", (owner,))
        conn.execute("UPDATE sources SET owner = ? WHERE kind = 'google' AND owner IS NULL", (owner,))
        conn.execute("UPDATE meetings SET owner = ? WHERE owner IS NULL", (owner,))
        conn.execute("UPDATE meeting_notes SET user = ? WHERE user IS NULL", (owner,))
        conn.execute("UPDATE reviews SET user = ? WHERE kind = 'meeting_item' AND user IS NULL", (owner,))


def get(conn: sqlite3.Connection, email: str | None) -> dict | None:
    if not email:
        return None
    row = conn.execute("SELECT * FROM users WHERE email = ?", (email.lower(),)).fetchone()
    return dict(row) if row else None


def is_allowed(conn: sqlite3.Connection, email: str) -> bool:
    email = (email or "").lower()
    return bool(email) and (email == owner_email() or get(conn, email) is not None)


def is_owner(email: str | None) -> bool:
    return bool(email) and email.lower() == owner_email()


def list_users(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM users ORDER BY role = 'member', name")]


def names(conn: sqlite3.Connection) -> dict[str, str]:
    """email -> display name (first name)."""
    out = {r["email"]: r["name"].split()[0] for r in conn.execute("SELECT email, name FROM users")}
    if owner_email() and owner_email() not in out:
        out[owner_email()] = _default_name(owner_email())
    return out


def add_user(conn: sqlite3.Connection, actor, email: str, name: str = "") -> dict:
    from watson.core import activity
    email = (email or "").strip().lower()
    if "@" not in email or " " in email:
        raise WatsonError(f"{email!r} isn't an email address")
    if get(conn, email):
        raise WatsonError(f"{email} already has access")
    with transaction(conn):
        conn.execute("INSERT INTO users (email, name, role, added_at) VALUES (?,?,?,?)",
                     (email, name.strip() or _default_name(email), "member", now()))
        activity.log(conn, actor, "user", 0, "create", {"email": [None, email]})
    return get(conn, email)


def remove_user(conn: sqlite3.Connection, actor, email: str) -> None:
    """Take away a member's access and their Claude connections. Their Inbox and
    meetings stay (never deleted), invisible to everyone else."""
    from watson.core import activity
    email = (email or "").strip().lower()
    if is_owner(email):
        raise WatsonError("The owner can't be removed")
    if not get(conn, email):
        raise WatsonError(f"No user {email}")
    with transaction(conn):
        conn.execute("DELETE FROM users WHERE email = ?", (email,))
        conn.execute("DELETE FROM company_members WHERE email = ?", (email,))
        conn.execute("UPDATE oauth_tokens SET revoked_at = ? WHERE email = ? AND revoked_at IS NULL", (now(), email))
        activity.log(conn, actor, "user", 0, "remove", {"email": [email, None]})
