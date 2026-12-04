"""Google Sheets task lists (e.g. a client's shared tracker), read-only.

A sheet is linked to a project like a repo (project page → Repos & sheets: paste
the sheet's URL). It's read with one of my connected Google accounts (the first
that can open it; Drive read-only, the first tab exported as CSV), so nothing
new needs enabling in Google Cloud. Watson never writes to the sheet.

check(): Drive's file `version` first (cheap); only when it changed is the tab
exported and hashed, and only a changed hash runs extract().
extract(): the columns are mapped once by the AI (which column is the title,
status, assignee, priority, ID, details; what each status value means in
Watson) and stored in `sources.config.columns`; rows are then parsed without AI.
A new header row or a new status value re-runs the mapping (columns from the
header and sample rows, then the status column's own values). Rows:
  - every row becomes a task, its status following the sheet (Watson only moves
    a status I set forward, as everywhere); finished rows come in as Done with
    the row's end date, so auto-archive files the history away;
  - "Assigned to" becomes the task's assignee: the board's Mine / All switch and
    the MCP overview show only tasks that aren't someone else's by default;
  - end dates are not imported as due dates (trackers keep stale estimates).
Every row goes through matching.reconcile like any source: exact fingerprint per
sheet, then one AI call against the project's other open tasks (repos, meetings,
WhatsApp, email, manual), so the same work in two places is one task. A row that
disappears from the sheet goes to Needs review (Mark done / Keep / Archive).
"""
import csv
import hashlib
import io
import json
import logging
import re

from watson import ai
from watson.core import WatsonError, activity, projects
from watson.db import now, transaction
from watson.model import Actor
from watson.sources.base import SourceAdapter, SourceItem, Snapshot
from watson.sources.matching import fingerprint

log = logging.getLogger(__name__)

URL_RE = re.compile(r"docs\.google\.com/spreadsheets/d/([\w-]{20,})")
DONE, CANCELLED = "done", "cancelled"
MAX_DETAIL = 600

MAP_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "integer", "description": "column index of the task title"},
        "details": {"type": "array", "items": {"type": "integer"}},
        "id": {"type": ["integer", "null"]},
        "status": {"type": ["integer", "null"]},
        "assignee": {"type": ["integer", "null"]},
        "priority": {"type": ["integer", "null"]},
        "end_date": {"type": ["integer", "null"], "description": "column with the end / completion date"},
        "statuses": {"type": "array", "items": {"type": "object", "properties": {
            "value": {"type": "string"},
            "watson": {"type": "string", "enum": ["todo", "in_progress", "blocked", "deferred", DONE, CANCELLED]}},
            "required": ["value", "watson"]}},
    },
    "required": ["title", "details", "id", "status", "assignee", "priority", "end_date", "statuses"],
}
STATUS_SCHEMA = {"type": "object", "properties": {"statuses": MAP_SCHEMA["properties"]["statuses"]},
                 "required": ["statuses"]}


def file_id(url: str) -> str:
    m = URL_RE.search(url or "")
    if not m:
        raise WatsonError("That isn't a Google Sheets link (docs.google.com/spreadsheets/d/...)")
    return m.group(1)


def is_sheet_url(s: str) -> bool:
    return bool(URL_RE.search(s or ""))


def _session(account: str):
    from watson.sources.google import GoogleSession
    return GoogleSession(account)


def _meta(g, fid: str) -> dict:
    return g.get(f"https://www.googleapis.com/drive/v3/files/{fid}", fields="name,version,modifiedTime,mimeType",
                 supportsAllDrives="true").json()


def _rows(g, fid: str) -> list[list[str]]:
    text = g.get(f"https://www.googleapis.com/drive/v3/files/{fid}/export", mimeType="text/csv").text
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text))]
    return [r for r in rows if any(r)]


def link(conn, actor: Actor, project_ref: str | int, url: str) -> dict:
    """Link a sheet to a project, read with the first connected Google account that can open it."""
    fid = file_id(url)
    project = projects.get_project(conn, project_ref)
    locator = f"docs.google.com/spreadsheets/d/{fid}"
    existing = conn.execute("SELECT id FROM sources WHERE kind = 'gsheet' AND locator = ? AND project_id = ?",
                            (locator, project["id"])).fetchone()
    if existing:
        projects.update_source(conn, existing["id"], enabled=1)  # in case it was unlinked
        return projects.get_source(conn, existing["id"])
    accounts = [s["locator"] for s in projects.list_sources(conn, kind="google") if s["enabled"]]
    meta, account, errors = None, None, []
    for a in accounts:
        try:
            meta = _meta(_session(a), fid)
            account = a
            break
        except WatsonError as e:
            errors.append(f"{a}: {str(e)[:80]}")
    if not meta:
        raise WatsonError("None of the connected Google accounts can open that sheet; share it with one of them"
                          + (f" ({'; '.join(errors)})" if errors else " (connect one in Settings → Google)"))
    if meta.get("mimeType") != "application/vnd.google-apps.spreadsheet":
        raise WatsonError("That link isn't a Google Sheet")
    with transaction(conn):
        sid = conn.execute(
            "INSERT INTO sources (kind, locator, name, project_id, config, created_at) VALUES ('gsheet',?,?,?,?,?)",
            (locator, meta["name"][:120], project["id"],
             json.dumps({"url": f"https://{locator}/edit", "account": account}), now())).lastrowid
        activity.log(conn, actor, "source", sid, "link",
                     {"project_id": [None, project["id"]], "locator": [None, locator]}, note=meta["name"])
    return projects.get_source(conn, sid)


# -- column mapping (AI, once per header) ---------------------------------------------

def _map_prompt(header: list[str], sample: list[list[str]], statuses: list[str]) -> str:
    cols = "\n".join(f"{i}: {h or '(no header)'}" for i, h in enumerate(header))
    rows = "\n".join(" | ".join(c[:60] for c in r) for r in sample)
    return f"""A Google Sheet is a project's task list. Map its columns for Watson, a task tracker.

Columns (index: header):
{cols}

Sample rows:
{rows}

title: the column with the task's name (a short summary; if there's only a long description, use that).
details: other columns worth keeping as context (description if not the title, comments, feature /
module, type bug or request, server). Not dates, not links. id: a task number/ID column, else null.
status, assignee (who it's assigned to), priority, end_date (end / completion date): their columns, else null.
statuses: for each status value seen in the sample rows, what it means in Watson (see below).
{STATUS_RULES}
Status values: {json.dumps(statuses)}"""


STATUS_RULES = ("todo (not started, TBD, blank), in_progress (being worked on, in review, ready to verify,"
                " pending release), blocked (waiting for info or the client), deferred (on hold), done (done,"
                " completed, closed, released), cancelled.")


def _status_prompt(header: str, values: list[str]) -> str:
    return f"""A project task sheet's status column is {header!r}. For EVERY value below, say what it means
for Watson, a task tracker: {STATUS_RULES}
Values: {json.dumps(values)}"""


def _mapping(conn, source: dict, header: list[str], body: list[list[str]]) -> dict:
    """Column mapping for this header, with a meaning for every status value in the sheet."""
    cfg = source["config"]
    cols = cfg.get("columns") or {}
    sig = hashlib.sha1(json.dumps(header).encode()).hexdigest()[:12]
    n = len(header)
    pick = lambda i: i if isinstance(i, int) and 0 <= i < n else None  # noqa: E731
    changed = False
    if cols.get("header") != sig:
        st_guess = next((i for i, h in enumerate(header) if "status" in h.lower()), None)
        sample_statuses = sorted({r[st_guess].lower() for r in body if st_guess is not None and st_guess < len(r)})
        out = ai.ask_json(_map_prompt(header, body[-15:], sample_statuses[:60]), MAP_SCHEMA)
        cols = {"header": sig, "title": pick(out["title"]),
                "details": [i for i in out["details"] if pick(i) is not None],
                "id": pick(out["id"]), "status": pick(out["status"]), "assignee": pick(out["assignee"]),
                "priority": pick(out["priority"]), "end_date": pick(out["end_date"]),
                "statuses": {s["value"].lower(): s["watson"] for s in out["statuses"]}}
        if cols["title"] is None:
            raise WatsonError("Couldn't tell which column holds the task titles")
        changed = True
    st = cols["status"]
    if st is not None:
        values = sorted({(r[st] if st < len(r) else "").lower() for r in body})
        unknown = [v for v in values if v not in cols["statuses"]]
        if unknown:
            out = ai.ask_json(_status_prompt(header[st], unknown[:100]), STATUS_SCHEMA)
            cols["statuses"] = {**cols["statuses"], **{s["value"].lower(): s["watson"] for s in out["statuses"]}}
            changed = True
    if changed:
        projects.update_source(conn, source["id"], config={**cfg, "columns": cols})
    return cols


_DATE_FORMATS = ("%Y-%m-%d", "%d/%b/%y", "%d/%b/%Y", "%d/%B/%y", "%d/%B/%Y", "%d/%m/%Y", "%d-%b-%Y", "%d %b %Y")


def _date(s: str) -> str | None:
    from datetime import datetime
    for f in _DATE_FORMATS:
        try:
            return datetime.strptime(s.strip(), f).date().isoformat()
        except ValueError:
            continue
    return None


# -- adapter ----------------------------------------------------------------------

class SheetAdapter(SourceAdapter):
    kind = "gsheet"

    def check(self, conn, source: dict, force: bool = False):
        cfg, state = source["config"], source["state"]
        g = _session(cfg["account"])
        fid = source["locator"].rsplit("/", 1)[1]
        meta = _meta(g, fid)
        if not force and state.get("version") == meta.get("version") and state.get("content_hash"):
            return None
        rows = _rows(g, fid)
        h = hashlib.sha256(json.dumps(rows).encode()).hexdigest()
        projects.update_source(conn, source["id"], state={**state, "version": meta.get("version"),
                                                           "modified": meta.get("modifiedTime")})
        if not force and h == state.get("content_hash"):
            return None
        return Snapshot(content_hash=h, revision=meta.get("version"), payload={"rows": rows})

    def extract(self, conn, source: dict, snapshot: Snapshot, run_id: int) -> list[SourceItem]:
        rows = snapshot.payload["rows"]
        if len(rows) < 2:
            return []
        header, body = rows[0], rows[1:]
        cols = _mapping(conn, source, header, body)
        cell = lambda r, i: (r[i] if i is not None and i < len(r) else "").strip()  # noqa: E731
        items, seen = [], set()
        ids = {cell(r, cols["id"]).upper() for r in body if cell(r, cols["id"])}
        for r in body:
            title = cell(r, cols["title"])
            if not title:
                continue
            status = cols["statuses"].get(cell(r, cols["status"]).lower(), "todo")
            rid = cell(r, cols["id"])
            ref = f"row {rid}" if rid else f"row {fingerprint(title)}"
            while ref in seen:
                ref += "+"
            seen.add(ref)
            who = cell(r, cols["assignee"])
            extra = [f"{header[i] or 'Note'}: {cell(r, i)}" for i in cols["details"]
                     if cell(r, i) and cell(r, i) != title]
            details = "\n".join(extra
                                + [f"Sheet status: {cell(r, cols['status'])}"] * bool(cell(r, cols["status"])))
            pri = cell(r, cols["priority"]).lower()
            items.append(SourceItem(
                ref=ref, title=(f"{rid}: " if rid else "") + title[:180],
                status=DONE if status == CANCELLED else status,
                priority=pri if pri in ("urgent", "high", "medium", "low") else None,
                blocked_reason=cell(r, cols["status"]) if status == "blocked" else None,
                done_date=_date(cell(r, cols.get("end_date"))) if status in (DONE, CANCELLED) else None,
                assignee=who, parent_ref=_parent_ref(rid, ids),
                details=details[:MAX_DETAIL], url=source["config"].get("url"),
                raw={"row": dict(zip(header, r)), "cancelled": status == CANCELLED}))
        return items

    def resolve_review(self, conn, actor, review, decision):
        raise WatsonError("Sheets have no reviews of their own")


SUB_ID = re.compile(r"^(.*\d)[-_. ]?([A-Za-z]{1,2})$")


def _parent_ref(rid: str, ids: set[str]) -> str | None:
    """A lettered row ID (SF512A, SF247-A) whose base ID (SF512) is also a row: its parent."""
    m = SUB_ID.match(rid or "")
    if not m:
        return None
    base = next((r for r in ids if r == m.group(1).upper()), None)
    return f"row {m.group(1)}" if base else None
