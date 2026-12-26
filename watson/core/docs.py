"""Docs: pages per project, next to its tasks (a very basic Notion).

Two kinds of page:
- **From a repo** (`source_id` + `path`): the files of a repo's docs/ folder in the
  watson-docs format, plus its root README.md (the project's front page) and the
  files the index lists under `include`. Read from the default branch by
  `sources/gitdocs.py` (`apply_source_docs`), read-only here: to change one,
  change the file in the repo. A file gone from the repo is gone from Watson.
- **Written in Watson** (`source_id` NULL): created and edited on the board or
  through MCP, nestable (`parent_id`, any depth), with versions (`doc_versions`:
  one per editing session, see VERSION_GAP) and a tombstone on delete (restorable,
  subpages too). A page in someone's private Inbox project is private to them.

Every read goes through `users.project_visible`, so a page is visible exactly when
its project is. Search is SQLite FTS5 over title, summary, tags and body.
"""
import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta

from watson.core import WatsonError, activity
from watson.db import now, today, transaction
from watson.model import Actor

TYPES = {"overview": "Overview", "guide": "Guide", "runbook": "Runbook", "reference": "Reference",
         "spec": "Spec", "decision": "Decision", "notes": "Notes", "index": "Index"}
STATUSES = ("current", "draft", "outdated", "superseded")
VERSION_GAP = timedelta(minutes=10)  # saves by one person closer together than this are one version
DOC_ROOTS = ("docs/", "dev-docs/")

_COLS = ("d.id, d.project_id, d.source_id, d.path, d.parent_id, d.position, d.title, d.type, d.summary,"
         " d.tags, d.status, d.updated_on, d.url, d.created_at, d.updated_at, d.created_by, d.updated_by,"
         " p.name AS project_name, p.slug AS project_slug, p.key AS project_key, p.icon AS project_icon,"
         " p.owner AS project_owner, s.name AS source_name, s.locator AS source_locator")
_FROM = (" FROM docs d JOIN projects p ON p.id = d.project_id LEFT JOIN sources s ON s.id = d.source_id"
         " WHERE d.deleted_at IS NULL AND (d.source_id IS NULL OR s.enabled = 1)")


def _visible() -> tuple[str, list]:
    from watson.core import users
    return users.project_visible("p")


def _dict(row) -> dict:
    d = dict(row)
    d["tags"] = json.loads(d.get("tags") or "[]")
    d["editable"] = d["source_id"] is None
    d["section"] = section(d)
    return d


def section(d: dict) -> str:
    """Where a page sits in its project's tree: 'pages' (written in Watson), 'front'
    (the repo's README.md), '' (top of docs/), or its folder below docs/ ('api',
    'addons'); a file listed under `include` sits in its own folder ('addons/gpt-mate')."""
    if d.get("source_id") is None:
        return "pages"
    path = d.get("path") or ""
    if path.lower() == "readme.md":
        return "front"
    for root in DOC_ROOTS:
        if path.startswith(root):
            path = path[len(root):]
            break
    return path.rsplit("/", 1)[0] if "/" in path else ""


def _project_ids(project) -> list[int] | None:
    if project is None:
        return None
    return list(project) if isinstance(project, (list, tuple, set)) else [project]


# -- read --------------------------------------------------------------------

def get_doc(conn: sqlite3.Connection, ref) -> dict:
    """A page by id (int or '12'), with its body, breadcrumbs (parents) and subpages."""
    s = str(ref).strip().lstrip("#")
    m = re.search(r"/docs/(\d+)", s)
    if m:
        s = m.group(1)
    if not s.isdigit():
        raise WatsonError(f"No doc {ref!r}")
    cond, args = _visible()
    row = conn.execute(f"SELECT {_COLS}, d.body{_FROM} AND d.id = ? AND {cond}", (int(s), *args)).fetchone()
    if not row:
        raise WatsonError(f"No doc {ref!r}")
    doc = _dict(row)
    doc["parents"], parent = [], doc["parent_id"]
    while parent:
        p = conn.execute("SELECT id, title, parent_id FROM docs WHERE id = ? AND deleted_at IS NULL",
                         (parent,)).fetchone()
        if not p or len(doc["parents"]) > 20:
            break
        doc["parents"].insert(0, {"id": p["id"], "title": p["title"]})
        parent = p["parent_id"]
    doc["children"] = [_dict(r) for r in conn.execute(
        f"SELECT {_COLS}{_FROM} AND d.parent_id = ? ORDER BY d.position, d.title COLLATE NOCASE", (doc["id"],))]
    return doc


def list_docs(conn: sqlite3.Connection, project=None, include_index: bool = False,
              order: str = "tree", limit: int | None = None) -> list[dict]:
    """Pages (no bodies) the current person may see; project = id or list of ids.
    order: 'tree' (by project, then path / position) or 'recent' (last changed first)."""
    cond, args = _visible()
    sql = f"SELECT {_COLS}{_FROM} AND {cond}"
    ids = _project_ids(project)
    if ids is not None:
        sql += f" AND d.project_id IN ({','.join('?' * len(ids))})" if ids else " AND 0"
        args += ids
    if not include_index:
        sql += " AND IFNULL(d.type, '') != 'index'"
    sql += (" ORDER BY d.updated_at DESC" if order == "recent"
            else " ORDER BY p.name COLLATE NOCASE, d.source_id IS NOT NULL, d.path, d.position, d.title COLLATE NOCASE")
    if limit:
        sql += f" LIMIT {int(limit)}"
    return [_dict(r) for r in conn.execute(sql, args)]


def counts(conn: sqlite3.Connection) -> dict[int, int]:
    """project id -> number of pages (index files not counted)."""
    cond, args = _visible()
    return {r[0]: r[1] for r in conn.execute(
        f"SELECT d.project_id, COUNT(*){_FROM} AND {cond} AND IFNULL(d.type, '') != 'index'"
        " GROUP BY d.project_id", args)}


def tree(conn: sqlite3.Connection, project_id: int) -> list[dict]:
    """A project's pages as groups for the sidebar:
    [{'kind': 'pages', 'title': 'Pages', 'items': [node...]},
     {'kind': 'repo', 'title': <repo>, 'front': doc|None, 'items': [doc...], 'folders': [(name, [doc...])]}]
    node = {**doc, 'children': [node...]} (pages written in Watson nest by parent)."""
    docs = list_docs(conn, project_id)
    groups = []
    pages = [d for d in docs if d["editable"]]
    if pages:
        by_parent: dict = {}
        ids = {d["id"] for d in pages}
        for d in pages:
            by_parent.setdefault(d["parent_id"] if d["parent_id"] in ids else None, []).append(d)

        def nodes(parent):
            return [{**d, "children": nodes(d["id"])} for d in
                    sorted(by_parent.get(parent, []), key=lambda d: (d["position"], d["title"].lower()))]
        groups.append({"kind": "pages", "title": "Pages", "items": nodes(None)})
    for source_id in dict.fromkeys(d["source_id"] for d in docs if not d["editable"]):
        mine = [d for d in docs if d["source_id"] == source_id]
        folders: dict[str, list] = {}
        for d in mine:
            if d["section"] not in ("front", ""):
                folders.setdefault(d["section"], []).append(d)
        for name, items in folders.items():  # decisions: newest first; everything else by title
            items.sort(key=(lambda d: d["path"]) if name.endswith("decisions") else (lambda d: d["title"].lower()),
                       reverse=name.endswith("decisions"))
        groups.append({"kind": "repo", "title": mine[0]["source_name"], "source_id": source_id,
                       "front": next((d for d in mine if d["section"] == "front"), None),
                       "items": sorted((d for d in mine if d["section"] == ""), key=lambda d: d["title"].lower()),
                       "folders": sorted(folders.items(), key=lambda kv: (kv[0].endswith("decisions"), kv[0]))})
    return groups


def _fts_query(text: str) -> str:
    words = re.findall(r"[\w][\w.+-]*", text.lower())
    return " ".join(f'"{w}"*' for w in words[:12])


def search(conn: sqlite3.Connection, query: str, project=None, limit: int = 30) -> list[dict]:
    """Pages matching every word (prefixes count: 'depl' finds deploy), best first:
    title hits over summary / tags over body; outdated and superseded pages last.
    Each result has `snippet` (text around a hit, hits wrapped in [[ ]])."""
    q = _fts_query(query)
    if not q:
        return []
    cond, args = _visible()
    sql = (f"SELECT {_COLS}, snippet(docs_fts, -1, '[[', ']]', ' … ', 18) AS snippet,"
           " bm25(docs_fts, 10.0, 5.0, 3.0, 1.0) AS score"
           f" FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid JOIN projects p ON p.id = d.project_id"
           " LEFT JOIN sources s ON s.id = d.source_id"
           f" WHERE docs_fts MATCH ? AND d.deleted_at IS NULL AND (d.source_id IS NULL OR s.enabled = 1) AND {cond}")
    args = [q, *args]
    ids = _project_ids(project)
    if ids is not None:
        sql += f" AND d.project_id IN ({','.join('?' * len(ids))})" if ids else " AND 0"
        args += ids
    sql += f" ORDER BY d.status IN ('outdated', 'superseded'), score LIMIT {int(limit)}"
    try:
        rows = conn.execute(sql, args).fetchall()
    except sqlite3.OperationalError:
        return []
    return [_dict(r) for r in rows]


def versions(conn: sqlite3.Connection, ref) -> list[dict]:
    doc = get_doc(conn, ref)
    return [dict(r) for r in conn.execute(
        "SELECT id, at, user, title, length(body) AS size FROM doc_versions WHERE doc_id = ? ORDER BY at DESC, id DESC",
        (doc["id"],))]


# -- write (pages written in Watson) ------------------------------------------

def _person(actor: Actor) -> str | None:
    from watson.core import users
    if not actor.is_me:
        raise WatsonError("Only a person writes pages")
    return users.acting_user()


def _editable(conn, ref) -> dict:
    doc = get_doc(conn, ref)
    if not doc["editable"]:
        raise WatsonError(f"{doc['title']!r} comes from {doc['source_name']} ({doc['path']}): "
                          "change the file in the repo")
    return doc


def _save_version(conn, doc_id: int, user: str | None, title: str, body: str, force_new: bool = False) -> bool:
    """Record the page as it is now. Saves by the same person within VERSION_GAP of their
    last version update that version (autosave makes many saves). -> True if a new one."""
    last = conn.execute("SELECT id, at, user FROM doc_versions WHERE doc_id = ? ORDER BY at DESC, id DESC LIMIT 1",
                        (doc_id,)).fetchone()
    if last and not force_new and last["user"] == user and datetime.fromisoformat(
            last["at"].replace("Z", "+00:00")) > datetime.now(UTC) - VERSION_GAP:
        conn.execute("UPDATE doc_versions SET at = ?, title = ?, body = ? WHERE id = ?", (now(), title, body, last["id"]))
        return False
    conn.execute("INSERT INTO doc_versions (doc_id, at, user, title, body) VALUES (?,?,?,?,?)",
                 (doc_id, now(), user, title, body))
    return True


def _check_parent(conn, project_id: int, parent, doc_id: int | None = None) -> int | None:
    if parent in (None, "", 0):
        return None
    p = _editable(conn, parent)
    if p["project_id"] != project_id:
        raise WatsonError("A subpage lives in its parent's project")
    seen = p
    while seen:  # no loops: a page can't go under itself or its own subpages
        if doc_id is not None and seen["id"] == doc_id:
            raise WatsonError("A page can't go under itself or its own subpages")
        seen = get_doc(conn, seen["parent_id"]) if seen["parent_id"] else None
    return p["id"]


def create_doc(conn: sqlite3.Connection, actor: Actor, project, title: str = "", body: str = "",
               parent=None, tags=None) -> dict:
    """A new page in a project ("Inbox" = the acting person's private one), optionally
    under another page (then in that page's project)."""
    from watson.core import projects, tasks
    user = _person(actor)
    if parent not in (None, "", 0) and project in (None, ""):
        project = get_doc(conn, parent)["project_id"]
    proj = projects.get_project(conn, project if project not in (None, "") else "Inbox")
    title = (title or "").strip()[:200] or "Untitled"
    parent_id = _check_parent(conn, proj["id"], parent)
    with transaction(conn):
        pos = conn.execute("SELECT IFNULL(MAX(position), 0) + 1 FROM docs WHERE project_id = ? AND source_id IS NULL"
                           " AND parent_id IS ?", (proj["id"], parent_id)).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO docs (project_id, parent_id, position, title, body, tags, updated_on, created_at, updated_at,"
            " created_by, updated_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (proj["id"], parent_id, pos, title, body or "", json.dumps(tasks.normalize_tags(tags)), today(),
             now(), now(), user, user))
        doc_id = cur.lastrowid
        _save_version(conn, doc_id, user, title, body or "", force_new=True)
        activity.log(conn, actor, "doc", doc_id, "create", {"title": [None, title], "project_id": [None, proj["id"]]})
    return get_doc(conn, doc_id)


def update_doc(conn: sqlite3.Connection, actor: Actor, ref, title: str | None = None, body: str | None = None,
               append: str | None = None, parent=..., project=None, tags=None, status: str | None = None,
               summary: str | None = None) -> dict:
    """Change a page written in Watson. append: text added at the end (a new paragraph).
    parent: a page to nest it under, or None for the top; project: move it (and its
    subpages) to another project, at the top there."""
    from watson.core import projects, tasks
    user = _person(actor)
    doc = _editable(conn, ref)
    new = {}
    if title is not None:
        new["title"] = title.strip()[:200] or "Untitled"
    if body is not None:
        new["body"] = body
    if append:
        new["body"] = (new.get("body", doc["body"]).rstrip() + "\n\n" + append.strip()).strip() + "\n"
    if tags is not None:
        new["tags"] = json.dumps(tasks.normalize_tags(tags))
    if summary is not None:
        new["summary"] = summary.strip()[:300]
    if status is not None:
        if status not in STATUSES:
            raise WatsonError(f"Status is one of {', '.join(STATUSES)}")
        new["status"] = status
    target_project = doc["project_id"]
    if project not in (None, ""):
        target_project = projects.get_project(conn, project)["id"]
        if target_project != doc["project_id"]:
            new["project_id"], new["parent_id"] = target_project, None
    if parent is not ... and "project_id" not in new:
        new["parent_id"] = _check_parent(conn, target_project, parent, doc["id"])
    changed = {k: v for k, v in new.items() if (json.loads(v) if k == "tags" else v) != doc.get(k)}
    if not changed:
        return doc
    with transaction(conn):
        sets = {**changed, "updated_at": now(), "updated_by": user, "updated_on": today()}
        conn.execute(f"UPDATE docs SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?", (*sets.values(), doc["id"]))
        if "project_id" in changed:  # subpages follow their parent
            for sub in _descendants(conn, doc["id"]):
                conn.execute("UPDATE docs SET project_id = ? WHERE id = ?", (target_project, sub))
        if {"title", "body"} & changed.keys():
            fresh = _save_version(conn, doc["id"], user, changed.get("title", doc["title"]),
                                  changed.get("body", doc["body"]))
        else:
            fresh = True
        if fresh:  # one log entry per editing session, not per autosave
            activity.log(conn, actor, "doc", doc["id"], "update",
                         {k: [None if k == "body" else doc.get(k), None if k == "body" else v]
                          for k, v in changed.items()})
    return get_doc(conn, doc["id"])


def restore_version(conn: sqlite3.Connection, actor: Actor, ref, version_id: int) -> dict:
    doc = _editable(conn, ref)
    v = conn.execute("SELECT * FROM doc_versions WHERE id = ? AND doc_id = ?", (version_id, doc["id"])).fetchone()
    if not v:
        raise WatsonError("No such version")
    user = _person(actor)
    with transaction(conn):
        conn.execute("UPDATE docs SET title = ?, body = ?, updated_at = ?, updated_by = ?, updated_on = ? WHERE id = ?",
                     (v["title"], v["body"], now(), user, today(), doc["id"]))
        _save_version(conn, doc["id"], user, v["title"], v["body"], force_new=True)
        activity.log(conn, actor, "doc", doc["id"], "restore_version", {"version": [None, version_id]})
    return get_doc(conn, doc["id"])


def _descendants(conn, doc_id: int) -> list[int]:
    out, todo = [], [doc_id]
    while todo:
        kids = [r[0] for r in conn.execute(
            f"SELECT id FROM docs WHERE deleted_at IS NULL AND parent_id IN ({','.join('?' * len(todo))})", todo)]
        out += kids
        todo = kids
    return out


def delete_doc(conn: sqlite3.Connection, actor: Actor, ref) -> dict:
    """A person deletes a page written in Watson, with its subpages (tombstones; restore_doc)."""
    _person(actor)
    doc = _editable(conn, ref)
    ts = now()
    ids = [doc["id"], *_descendants(conn, doc["id"])]
    with transaction(conn):
        conn.execute(f"UPDATE docs SET deleted_at = ? WHERE id IN ({','.join('?' * len(ids))})", (ts, *ids))
        activity.log(conn, actor, "doc", doc["id"], "delete", {"title": [doc["title"], None]},
                     note=f"{len(ids) - 1} subpages too" if len(ids) > 1 else None)
    return doc


def restore_doc(conn: sqlite3.Connection, actor: Actor, doc_id: int) -> dict:
    """Undo a delete: the page and the subpages deleted with it."""
    _person(actor)
    row = conn.execute("SELECT id, deleted_at, project_id FROM docs WHERE id = ? AND source_id IS NULL",
                       (int(doc_id),)).fetchone()
    if not row or not row["deleted_at"]:
        raise WatsonError("Nothing to restore")
    from watson.core import projects
    projects.get_project(conn, row["project_id"])  # visible to me?
    ids, todo = [row["id"]], [row["id"]]
    while todo:
        kids = [r[0] for r in conn.execute(
            f"SELECT id FROM docs WHERE deleted_at = ? AND parent_id IN ({','.join('?' * len(todo))})",
            (row["deleted_at"], *todo))]
        ids += kids
        todo = kids
    with transaction(conn):
        conn.execute(f"UPDATE docs SET deleted_at = NULL WHERE id IN ({','.join('?' * len(ids))})", ids)
        activity.log(conn, actor, "doc", row["id"], "restore", {})
    return get_doc(conn, row["id"])


# -- repo docs (sources/gitdocs.py) --------------------------------------------

def source_blobs(conn: sqlite3.Connection, source_id: int) -> dict[str, str]:
    """path -> blob id of a repo's pages in Watson."""
    return {r[0]: r[1] for r in conn.execute("SELECT path, blob FROM docs WHERE source_id = ?", (source_id,))}


def apply_source_docs(conn: sqlite3.Connection, source: dict, changed: list[dict], keep: set[str]) -> dict:
    """Bring a repo's pages in line with the repo, in one transaction: `changed` pages
    (path, blob, url, title, type, summary, tags, status, updated_on, body) are added or
    replaced; pages whose path isn't in `keep` are removed. -> counts."""
    added = updated = 0
    with transaction(conn):
        existing = source_blobs(conn, source["id"])
        for d in changed:
            vals = (d["title"], d.get("type"), d.get("summary") or "", json.dumps(d.get("tags") or []),
                    d.get("status") or "current", d.get("updated_on"), d["body"], d["blob"], d.get("url"))
            if d["path"] in existing:
                conn.execute("UPDATE docs SET title = ?, type = ?, summary = ?, tags = ?, status = ?, updated_on = ?,"
                             " body = ?, blob = ?, url = ?, updated_at = ?, project_id = ?"
                             " WHERE source_id = ? AND path = ?",
                             (*vals, now(), source["project_id"], source["id"], d["path"]))
                updated += 1
            else:
                conn.execute("INSERT INTO docs (title, type, summary, tags, status, updated_on, body, blob, url,"
                             " project_id, source_id, path, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (*vals, source["project_id"], source["id"], d["path"], now(), now()))
                added += 1
        gone = [p for p in existing if p not in keep]
        for p in gone:
            conn.execute("DELETE FROM docs WHERE source_id = ? AND path = ?", (source["id"], p))
    return {"added": added, "updated": updated, "removed": len(gone)}


def remove_source_docs(conn: sqlite3.Connection, source_id: int) -> int:
    """A repo's docs are switched off or the repo is unlinked: its pages leave Watson
    (and are read afresh if it comes back)."""
    from watson.core import projects
    src = projects.get_source(conn, source_id)
    if "docs_hash" in src["state"]:
        projects.update_source(conn, source_id, state={k: v for k, v in src["state"].items() if k != "docs_hash"})
    with transaction(conn):
        return conn.execute("DELETE FROM docs WHERE source_id = ?", (source_id,)).rowcount


def set_source_docs(conn: sqlite3.Connection, actor: Actor, source_id: int, on: bool) -> dict:
    """Turn reading a repo's docs/ on or off (per repo, while docs are piloted)."""
    from watson.core import projects
    src = projects.get_source(conn, source_id)
    if src["kind"] != "git":
        raise WatsonError("Docs are read from git repos only")
    if src["project_id"]:
        projects.get_project(conn, src["project_id"])  # visible to me?
    projects.update_source(conn, source_id, config={**src["config"], "docs": bool(on)})
    removed = remove_source_docs(conn, source_id)  # on: read afresh on the next sync
    with transaction(conn):
        activity.log(conn, actor, "source", source_id, "docs_on" if on else "docs_off", {"docs": [not on, bool(on)]},
                     note=f"{removed} pages removed" if removed else None)
    return {"source": src["name"], "docs": bool(on), "removed": removed}
