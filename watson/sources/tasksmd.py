"""Parser for the TASKS.md standard (and the task files it lists).

    ---
    task_files:
      - tasks/apple.md: iOS and Mac app
    ---
    ## In progress | To do | Blocked | Deferred | Done
    - [ ] Title · priority: high · due: 2026-12-01 · tags: ios, web · blocked-by: x · effort: 2h
      - detail lines (indented)
"""
import re
from datetime import date

import yaml

from watson.sources.base import SourceItem

SECTION_STATUS = {
    "in progress": "in_progress", "doing": "in_progress",
    "to deploy": "to_deploy", "ready to deploy": "to_deploy", "deploy": "to_deploy",
    "ready for release": "to_deploy", "to release": "to_deploy",
    "to do": "todo", "todo": "todo", "backlog": "todo", "next": "todo",
    "blocked": "blocked", "waiting": "blocked",
    "deferred": "deferred", "later": "deferred", "someday": "deferred",
    "done": "done", "completed": "done",
}
PRIORITY_WORDS = {"urgent": "urgent", "critical": "urgent", "p0": "urgent", "high": "high",
                  "p1": "high", "medium": "medium", "med": "medium", "normal": "medium",
                  "p2": "medium", "low": "low", "p3": "low"}

_ITEM = re.compile(r"^[-*] \[(?P<check>[ xX])\] (?P<text>.+)$")
_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n?", re.S)


def split_frontmatter(text: str) -> tuple[dict, str, int]:
    """-> (frontmatter dict, body, number of lines the frontmatter took)."""
    m = _FRONTMATTER.match(text)
    if not m:
        return {}, text, 0
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), text[m.end():], m.group(0).count("\n")


def task_files(frontmatter: dict) -> list[str]:
    """task_files entries may be 'path' or 'path: description'."""
    out = []
    for entry in frontmatter.get("task_files") or []:
        if isinstance(entry, dict):
            out.extend(str(k) for k in entry)
        elif isinstance(entry, str):
            out.append(entry.split(":", 1)[0].strip())
    return [p.strip().lstrip("./") for p in out if p.strip()]


def parse_effort(value: str) -> float | None:
    m = re.match(r"^\s*([\d.]+)\s*(m|min|mins|h|hr|hrs|hours?|d|days?)?\s*$", value.lower())
    if not m:
        return None
    n, unit = float(m.group(1)), (m.group(2) or "h")
    return round(n / 60, 2) if unit.startswith("m") else n * 8 if unit.startswith("d") else n


def parse_file(path: str, text: str, link: callable = None) -> list[SourceItem]:
    """Parse one task file. `link(path, line)` builds the source URL."""
    _, body, offset = split_frontmatter(text)
    items: list[SourceItem] = []
    section: str | None = None
    current: SourceItem | None = None
    for i, line in enumerate(body.splitlines(), start=offset + 1):
        if line.startswith("#"):
            heading = line.lstrip("#").strip().lower()
            section = SECTION_STATUS.get(heading, section if line.startswith("# ") else None)
            current = None
            continue
        m = _ITEM.match(line)
        if m and section:
            current = _item(path, m.group("text"), section, m.group("check") != " ", i)
            if link:
                current.url = link(path, i)
            items.append(current)
        elif current and line.startswith((" ", "\t")) and line.strip():
            detail = re.sub(r"^[-*] ", "", line.strip())
            current.details = f"{current.details}\n{detail}".strip()
        elif not line.strip():
            continue
        else:
            current = None
    return items


def _item(path: str, text: str, section: str, checked: bool, line: int) -> SourceItem:
    parts = [p.strip() for p in re.split(r"\s+·\s+", text)]
    title, meta = parts[0], {}
    for p in parts[1:]:
        if ":" in p:
            k, v = p.split(":", 1)
            meta[k.strip().lower().replace("_", "-")] = v.strip()
        else:
            meta.setdefault("flags", []).append(p)
    status = "done" if checked else section
    item = SourceItem(ref=path, title=title, status=status,
                      raw={"file": path, "line": line, "section": section, "meta": meta})
    item.priority = PRIORITY_WORDS.get(meta.get("priority", "").lower())
    due = meta.get("due") or meta.get("deadline")
    if due:
        try:
            item.due_date = date.fromisoformat(due).isoformat()
        except ValueError:
            pass
    if status == "done" and meta.get("done"):
        try:
            item.done_date = date.fromisoformat(meta["done"]).isoformat()
        except ValueError:
            pass
    item.blocked_reason = meta.get("blocked-by") or meta.get("reason") or meta.get("waiting-on")
    item.tags = [t.strip() for t in re.split(r"[,;]", meta.get("tags") or meta.get("tag") or "") if t.strip()]
    effort = meta.get("effort") or meta.get("estimate")
    if effort:
        item.effort_hours = parse_effort(effort)
    return item
