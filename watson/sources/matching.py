"""Reconcile a source's items with Watson tasks (dedup across scans and sources).

1. Exact: an item whose normalized-title fingerprint equals a link's fingerprint
   from an earlier scan of the same source is the same task.
2. AI: leftover items are compared with (a) this source's links that weren't
   matched (reworded tasks) and (b) open tasks of the same project from other
   sources or added by hand (cross-source dedup). Confident matches link up;
   unsure ones become new tasks plus a possible_duplicate review.
3. Leftover items become new auto-detected tasks. Links that no longer match
   anything are marked not present, and their task goes to Needs review.

All AI calls happen before the write transaction, so a failure changes nothing.
"""
import hashlib
import json
import logging
import re
from collections import defaultdict

from watson import ai
from watson.core import activity, reviews, tasks
from watson.db import now, transaction
from watson.model import Actor
from watson.sources.base import SourceItem

log = logging.getLogger(__name__)

MATCH_CONFIDENT = 0.8
MATCH_UNSURE = 0.5
AI_BATCH = 60  # new items per AI matching call

MATCH_SCHEMA = {
    "type": "object",
    "properties": {"matches": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "item": {"type": "string", "description": "new item key, e.g. n3"},
            "task_id": {"type": "integer"},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "reason": {"type": "string"},
        },
        "required": ["item", "task_id", "confidence", "reason"]}}},
    "required": ["matches"],
}


def fingerprint(title: str) -> str:
    norm = re.sub(r"[^\w]+", " ", title.lower()).strip()
    return hashlib.sha1(norm.encode()).hexdigest()[:16]


def reconcile(conn, actor: Actor, source: dict, items: list[SourceItem], run_id: int,
              use_ai: bool = True, removals: bool = True) -> dict:
    """removals=False for append-only sources (meeting notes): an item missing from
    a later batch doesn't mean it left the source."""
    links = [dict(r) for r in conn.execute(
        "SELECT l.*, t.status AS task_status, t.deleted_at AS task_deleted FROM task_links l"
        " JOIN tasks t ON t.id = l.task_id"
        " WHERE l.source_id = ? ORDER BY l.id", (source["id"],))]
    by_fp = defaultdict(list)
    for link in links:
        by_fp[link["fingerprint"]].append(link)

    matched: list[tuple[SourceItem, int, dict | None]] = []  # (item, task_id, link or None)
    used_links: set[int] = set()
    pending: list[SourceItem] = []
    for item in items:
        link = next((l for l in by_fp[fingerprint(item.title)] if l["id"] not in used_links), None)
        if link:
            used_links.add(link["id"])
            matched.append((item, link["task_id"], link))
        else:
            pending.append(item)

    duplicates: list[tuple[SourceItem, int, str]] = []
    ai_count = 0
    # Finished items (e.g. a sheet's history) are only matched exactly, never by AI.
    to_match = [i for i in pending if i.status != "done"]
    if to_match and use_ai:
        ai_matched, duplicates = [], []
        for start in range(0, len(to_match), AI_BATCH):
            m, d = _ai_match(conn, source, to_match[start:start + AI_BATCH], links, used_links)
            ai_matched += m
            duplicates += d
            used_links.update(link["id"] for _, _, link in m if link)
        for item, task_id, link in ai_matched:
            if link:
                used_links.add(link["id"])
            matched.append((item, task_id, link))
        pending = [i for i in pending if all(i is not m[0] for m in ai_matched)]
        ai_count = len(ai_matched)

    summary = {"items": len(items), "created": 0, "updated": 0, "removed": 0, "back": 0,
               "ai_matched": ai_count}
    with transaction(conn):
        for item, task_id, link in matched:
            if link and link["task_deleted"]:  # I deleted it: the source item stays ignored
                _save_link(conn, task_id, source, item, link)
                continue
            if _apply_match(conn, actor, source, item, task_id, link, run_id):
                summary["updated"] += 1
            if tasks.get_task(conn, task_id)["removed_from_source"]:
                tasks.mark_back_in_source(conn, actor, task_id, run_id)
                summary["back"] += 1
        for item in pending:
            task = _create(conn, actor, source, item, run_id)
            summary["created"] += 1
            dup = next((d for d in duplicates if d[0] is item), None)
            if dup:
                reviews.open_review(conn, "possible_duplicate", task_id=task["id"],
                                    source_id=source["id"],
                                    payload={"other_task_id": dup[1], "reason": dup[2]})
        for link in links if removals else []:
            if link["id"] in used_links or not link["present"]:
                continue
            conn.execute("UPDATE task_links SET present = 0 WHERE id = ?", (link["id"],))
            still_elsewhere = conn.execute(
                "SELECT 1 FROM task_links WHERE task_id = ? AND present = 1 AND id != ?",
                (link["task_id"], link["id"])).fetchone()
            if not still_elsewhere and link["task_status"] != "archived" and not link["task_deleted"]:
                tasks.mark_removed_from_source(conn, actor, link["task_id"], run_id,
                                               detail={"ref": link["ref"],
                                                       "title": link["source_title"]})
                summary["removed"] += 1
    return summary


def _item_fields(item: SourceItem, primary: bool) -> dict:
    """Fields an item proposes for its task. Only the primary source may clear values."""
    fields = {"status": item.status, "priority": item.priority, "due_date": item.due_date,
              "blocked_reason": item.blocked_reason, "effort_hours": item.effort_hours}
    if item.tags is not None:  # only sources that state tags (TASKS.md) set or clear them
        fields["tags"] = item.tags
    if item.assignee is not None:  # likewise for who it's assigned to (sheets)
        fields["assignee"] = item.assignee or None
    if primary:
        fields.update(title=item.title, details=item.details, source_url=item.url)
        return fields
    return {k: v for k, v in fields.items() if v not in (None, [])}


def _apply_match(conn, actor, source, item, task_id, link, run_id) -> bool:
    task = tasks.get_task(conn, task_id)
    primary = task["source_id"] in (None, source["id"])
    fields = _item_fields(item, primary)
    if task["source_id"] is None:
        fields["source_id"] = source["id"]
    applied = tasks.update_task(conn, actor, task_id, run_id=run_id,
                                completed_on=item.done_date if item.status == "done" else None, **fields)
    tasks.touch_seen(conn, task_id)
    _save_link(conn, task_id, source, item, link)
    return bool(applied)


def _create(conn, actor, source, item, run_id) -> dict:
    task = tasks.create_source_task(
        conn, actor, title=item.title, project_id=item.project_id or source["project_id"],
        source_id=source["id"], source_url=item.url, run_id=run_id, status=item.status,
        priority=item.priority, due_date=item.due_date, blocked_reason=item.blocked_reason,
        effort_hours=item.effort_hours, details=item.details, tags=item.tags, assignee=item.assignee or None,
        completed_at=f"{item.done_date}T12:00:00Z" if item.status == "done" and item.done_date else None)
    _save_link(conn, task["id"], source, item, None)
    return task


def _save_link(conn, task_id, source, item, link) -> None:
    ts = now()
    values = (item.ref, item.title, item.status, fingerprint(item.title),
              json.dumps(item.raw, default=str), item.url, ts)
    if link:
        conn.execute("UPDATE task_links SET ref = ?, source_title = ?, source_status = ?,"
                     " fingerprint = ?, raw = ?, url = ?, last_seen_at = ?, present = 1,"
                     " task_id = ? WHERE id = ?", (*values, task_id, link["id"]))
    else:
        conn.execute("INSERT INTO task_links (ref, source_title, source_status, fingerprint, raw,"
                     " url, last_seen_at, task_id, source_id, first_seen_at)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?)"
                     " ON CONFLICT (task_id, source_id) DO UPDATE SET ref = excluded.ref,"
                     " source_title = excluded.source_title, source_status = excluded.source_status,"
                     " fingerprint = excluded.fingerprint, raw = excluded.raw, url = excluded.url,"
                     " last_seen_at = excluded.last_seen_at, present = 1",
                     (*values, task_id, source["id"], ts))


def _ai_match(conn, source, pending, links, used_links):
    """-> (matches [(item, task_id, link|None)], unsure [(item, task_id, reason)])."""
    candidates: dict[int, dict] = {}
    for link in links:
        if link["id"] not in used_links:
            candidates[link["task_id"]] = {"task_id": link["task_id"], "title": link["source_title"],
                                           "where": f"earlier scan of this source ({link['ref']})",
                                           "status": link["task_status"], "link": link}
    # Cross-source dedup: open tasks of the source's project, or (cross-project
    # sources like meetings) of the projects the new items belong to.
    project_ids = [source["project_id"]] if source["project_id"] else \
        sorted({it.project_id for it in pending if it.project_id})
    linked_here = {l["task_id"] for l in links}
    for pid in project_ids:
        for t in tasks.list_tasks(conn, project=pid):
            if t["id"] not in linked_here and t["id"] not in candidates:
                candidates[t["id"]] = {"task_id": t["id"], "title": t["title"],
                                       "where": "added by hand" if not t["source_id"]
                                       else f"another source ({t['source_name']})",
                                       "status": t["status"], "link": None}
    if not candidates:
        return [], []
    new = {f"n{i}": item for i, item in enumerate(pending, 1)}
    prompt = (
        "Watson tracks tasks from several sources. Decide which NEW items are the same piece of "
        "work as an EXISTING task (reworded, re-scoped slightly, or moved between files/sections). "
        "Different versions, platforms or deliverables are different tasks. Only return pairs "
        "you believe match; each existing task and each new item at most once. confidence: "
        "1.0 certain, 0.8 very likely, 0.5 possible.\n\n"
        "NEW items:\n" + "\n".join(
            f"- {k}: {it.title} [{it.status}] ({it.ref})" + (f" — {it.details[:200]}" if it.details else "")
            for k, it in new.items())
        + "\n\nEXISTING tasks:\n" + "\n".join(
            f"- task_id {c['task_id']}: {c['title']} [{c['status']}] ({c['where']})"
            for c in candidates.values()))
    out = ai.ask_json(prompt, MATCH_SCHEMA)
    matches, unsure, seen_items, seen_tasks = [], [], set(), set()
    for m in sorted(out["matches"], key=lambda m: -m["confidence"]):
        item, cand = new.get(m["item"]), candidates.get(m["task_id"])
        if not item or not cand or m["item"] in seen_items or m["task_id"] in seen_tasks:
            continue
        seen_items.add(m["item"])
        seen_tasks.add(m["task_id"])
        log.info("AI match %.2f: %r -> task %s (%s)", m["confidence"], item.title, m["task_id"], m["reason"])
        if m["confidence"] >= MATCH_CONFIDENT:
            matches.append((item, m["task_id"], cand["link"]))
        elif m["confidence"] >= MATCH_UNSURE:
            unsure.append((item, m["task_id"], m["reason"]))
    return matches, unsure


def resolve_duplicate(conn, actor: Actor, review: dict, decision: str) -> None:
    """possible_duplicate: 'merge' folds the new task into the existing one (the new
    task is archived, never deleted); 'keep' leaves both."""
    if decision != "merge":
        return
    new_id, old_id = review["task_id"], review["payload"]["other_task_id"]
    taken = conn.execute("SELECT 1 FROM task_links WHERE task_id = ? AND source_id = ?",
                         (old_id, review["source_id"])).fetchone()
    if not taken:
        conn.execute("UPDATE task_links SET task_id = ? WHERE task_id = ? AND source_id = ?",
                     (old_id, new_id, review["source_id"]))
    tasks.update_task(conn, actor, new_id, status="archived",
                      note=f"merged into {tasks.get_task(conn, old_id)['ref']}")
    activity.log(conn, actor, "task", old_id, "merge", {"merged_from": [None, new_id]})
