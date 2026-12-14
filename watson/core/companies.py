"""Companies: a level above projects (e.g. Kreg, 8apps, SimplifyS).

A project belongs to at most one company (`projects.company_id`). A company's members
(`company_members`, people with board access) see all its projects; `project_members`
still grants single projects. Company-level work (sales conversations, admin) lives in the
company's general project (`companies.general_project_id`), an ordinary project, so those
tasks get IDs, the board and matching like any other. `team` lists people tasks may be
assigned to who have no board access (names only). Owner only.
"""
import json
import sqlite3

from watson.core import WatsonError, activity, projects
from watson.db import now, transaction
from watson.model import Actor


def _row(conn, r) -> dict:
    c = dict(r)
    c["team"] = json.loads(c["team"] or "[]")
    c["members"] = [m["email"] for m in conn.execute(
        "SELECT email FROM company_members WHERE company_id = ? ORDER BY email", (c["id"],))]
    return c


def list_companies(conn: sqlite3.Connection) -> list[dict]:
    """Companies the current person can see: the owner all, a member the ones they belong to
    or have a project in."""
    from watson.core import users
    cond, args = users.project_visible("p")
    rows = conn.execute(
        "SELECT * FROM companies c WHERE ? IS NULL OR ? OR c.id IN (SELECT company_id FROM company_members"
        f" WHERE email = ?) OR c.id IN (SELECT p.company_id FROM projects p WHERE {cond}) ORDER BY lower(c.name)",
        (users.current(), users.is_owner(users.current()), users.current(), *args)).fetchall()
    return [_row(conn, r) for r in rows]


def get_company(conn: sqlite3.Connection, ref: str | int) -> dict:
    s = str(ref).strip().lstrip("@")
    for c in list_companies(conn):
        if s.isdigit() and c["id"] == int(s) or s.lower() in (c["slug"], c["key"].lower(), c["name"].lower()):
            return c
    raise WatsonError(f"No company {ref!r}")


def project_ids(conn: sqlite3.Connection, company_id: int) -> list[int]:
    """The company's projects the current person can see."""
    return [p["id"] for p in projects.list_projects(conn, include_archived=True) if p["company_id"] == company_id]


def create_company(conn: sqlite3.Connection, actor: Actor, name: str, key: str | None = None,
                   general_type: str = "own_product", team: list[str] = ()) -> dict:
    """A company and its general project ("<name> (general)", key = the company key)."""
    name = name.strip()
    if not name:
        raise WatsonError("Company name is required")
    slug = projects.slugify(name)
    if conn.execute("SELECT 1 FROM companies WHERE slug = ?", (slug,)).fetchone():
        raise WatsonError(f"A company called {name!r} already exists")
    general = projects.create_project(conn, actor, f"{name} (general)", general_type, key=key,
                                      context=f"Company-level work for {name}: sales conversations, admin,"
                                              " anything not tied to one project.")
    with transaction(conn):
        ts = now()
        cid = conn.execute(
            "INSERT INTO companies (key, slug, name, team, general_project_id, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (general["key"], slug, name, json.dumps(_names(team)), general["id"], ts, ts)).lastrowid
        conn.execute("UPDATE projects SET company_id = ? WHERE id = ?", (cid, general["id"]))
        activity.log(conn, actor, "company", cid, "create", {"name": [None, name], "key": [None, general["key"]]})
    return get_company(conn, cid)


def _names(team) -> list[str]:
    return list(dict.fromkeys(n.strip() for n in team if n and n.strip()))


def update_company(conn: sqlite3.Connection, actor: Actor, ref: str | int, name: str | None = None,
                   team: list[str] | None = None) -> dict:
    c = get_company(conn, ref)
    diff = {}
    if name is not None and name.strip() and name.strip() != c["name"]:
        diff["name"] = (c["name"], name.strip())
    if team is not None and _names(team) != c["team"]:
        diff["team"] = (c["team"], _names(team))
    if not diff:
        return c
    with transaction(conn):
        if "name" in diff:
            conn.execute("UPDATE companies SET name = ?, slug = ? WHERE id = ?",
                         (diff["name"][1], projects.slugify(diff["name"][1]), c["id"]))
        if "team" in diff:
            conn.execute("UPDATE companies SET team = ? WHERE id = ?", (json.dumps(diff["team"][1]), c["id"]))
        conn.execute("UPDATE companies SET updated_at = ? WHERE id = ?", (now(), c["id"]))
        activity.log(conn, actor, "company", c["id"], "update", diff)
    return get_company(conn, c["id"])


def set_project_company(conn: sqlite3.Connection, actor: Actor, project_ref: str | int,
                        company_ref: str | int | None) -> dict:
    p = projects.get_project(conn, project_ref)
    if p["owner"]:
        raise WatsonError("A private Inbox belongs to no company")
    c = get_company(conn, company_ref) if company_ref not in (None, "") else None
    if p["company_id"] and not c and conn.execute(
            "SELECT 1 FROM companies WHERE general_project_id = ?", (p["id"],)).fetchone():
        raise WatsonError("A company's general project stays in its company")
    new = c["id"] if c else None
    if new == p["company_id"]:
        return p
    with transaction(conn):
        conn.execute("UPDATE projects SET company_id = ?, updated_at = ? WHERE id = ?", (new, now(), p["id"]))
        activity.log(conn, actor, "project", p["id"], "update", {"company_id": [p["company_id"], new]})
    return projects.get_project(conn, p["id"])


def set_member(conn: sqlite3.Connection, actor: Actor, company_ref: str | int, email: str, enabled: bool) -> None:
    from watson.core import users
    c = get_company(conn, company_ref)
    u = users.get(conn, email)
    if not u:
        raise WatsonError(f"No user {email}: add them in Settings → People first")
    if u["role"] == "owner":
        raise WatsonError("The owner sees every company")
    with transaction(conn):
        if enabled:
            conn.execute("INSERT OR IGNORE INTO company_members (company_id, email, added_at) VALUES (?,?,?)",
                         (c["id"], u["email"], now()))
        else:
            conn.execute("DELETE FROM company_members WHERE company_id = ? AND email = ?", (c["id"], u["email"]))
        activity.log(conn, actor, "company", c["id"], "share" if enabled else "unshare",
                     {"member": [None, u["email"]] if enabled else [u["email"], None]})


def general_project(conn: sqlite3.Connection, company_ref: str | int) -> dict:
    return projects.get_project(conn, get_company(conn, company_ref)["general_project_id"])
