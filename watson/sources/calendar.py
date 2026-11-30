"""Calendar events (from connected Google accounts) as the reference for which
meetings happened, so Watson can show the ones whose notes never arrived.

- upsert(): store an account's meeting-like events (timed, with a conference
  link or other attendees; not declined / cancelled / focus time / OOO).
- link(): attach event instances (iCalUID + start) to Watson meetings, one
  instance per meeting: via an attached Gemini notes doc that Watson received,
  else same IST day, start within an hour, and a similar title or shared attendees.
- missing_notes(): past events (ended > 1 h ago, last N days) with no meeting
  linked and not dismissed, one row per real event instance (iCalUID + start) across accounts.
"""
import json
import re
from datetime import UTC, datetime, timedelta

from watson import config
from watson.db import now, transaction

GRACE = timedelta(hours=1)  # Gemini notes usually arrive within ~30 min of the call
SKIP_TYPES = {"outOfOffice", "focusTime", "workingLocation", "birthday", "fromGmail"}


def _utc(dt: str) -> datetime:
    return datetime.fromisoformat(dt.replace("Z", "+00:00")).astimezone(UTC)


def is_meeting(ev: dict, me: str) -> bool:
    if ev.get("status") == "cancelled" or ev.get("eventType") in SKIP_TYPES:
        return False
    if "dateTime" not in ev.get("start", {}):  # all-day
        return False
    attendees = ev.get("attendees") or []
    mine = next((a for a in attendees if a.get("self") or (a.get("email") or "").lower() == me), None)
    if mine and mine.get("responseStatus") == "declined":
        return False
    others = [a for a in attendees if not a.get("self") and not a.get("resource")
              and (a.get("email") or "").lower() != me]
    return bool(ev.get("hangoutLink") or ev.get("conferenceData") or others)


def upsert(conn, source_id: int, me: str, events: list[dict]) -> int:
    n = 0
    with transaction(conn):
        for ev in events:
            if not is_meeting(ev, me):
                continue
            start, end = _utc(ev["start"]["dateTime"]), _utc(ev["end"]["dateTime"])
            local = start.astimezone(config.TZ)
            attendees = sorted({(a.get("email") or "").lower() for a in ev.get("attendees") or []
                                if a.get("email") and not a.get("resource")})
            conf = ev.get("hangoutLink") or next(
                (e.get("uri") for e in (ev.get("conferenceData") or {}).get("entryPoints", [])
                 if e.get("entryPointType") == "video"), None)
            docs = [a["fileId"] for a in ev.get("attachments") or [] if a.get("fileId")]
            conn.execute(
                "INSERT INTO calendar_events (source_id, event_id, ical_uid, title, start_at, end_at, date, start_time,"
                " attendees, organizer, conference, doc_ids, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT (source_id, event_id) DO UPDATE SET title = excluded.title, start_at = excluded.start_at,"
                " end_at = excluded.end_at, date = excluded.date, start_time = excluded.start_time,"
                " attendees = excluded.attendees, conference = excluded.conference, doc_ids = excluded.doc_ids,"
                " updated_at = excluded.updated_at",
                (source_id, ev["id"], ev.get("iCalUID") or ev["id"], (ev.get("summary") or "(no title)")[:300],
                 start.strftime("%Y-%m-%dT%H:%M:%SZ"), end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                 local.date().isoformat(), local.strftime("%H:%M"), json.dumps(attendees),
                 ((ev.get("organizer") or {}).get("email") or "").lower() or None, conf, json.dumps(docs), now()))
            n += 1
        skip = json.loads(conn.execute("SELECT config FROM sources WHERE id = ?", (source_id,)).fetchone()["config"]).get("skip_series", [])
        for key in skip:  # series I said never have notes
            conn.execute("UPDATE calendar_events SET dismissed_at = ? WHERE source_id = ? AND dismissed_at IS NULL"
                         " AND substr(event_id, 1, ?) = ?", (now(), source_id, len(key) + 1, key + "_"))
    return n


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(w) > 2} - {"the", "and", "with", "call", "meeting", "sync"}


def _minutes(t: str | None) -> int | None:
    if not t or not re.fullmatch(r"\d{1,2}:\d{2}", t):
        return None
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def _close(d1: str, d2: str | None, days: int = 1) -> bool:
    return bool(d2) and abs((datetime.fromisoformat(d1) - datetime.fromisoformat(d2)).days) <= days


def link(conn) -> int:
    """Attach events that have started to meetings. Returns how many were linked.

    An event is one instance (iCalUID + start): instances of a recurring series
    share the iCalUID, and the same instance can sit in several accounts. Each
    meeting gets at most one instance: an attached Gemini doc Watson received
    (meeting within a day of the event) wins, then the best time/title/attendee
    match on the same day."""
    started = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    events: dict[tuple, dict] = {}
    for r in conn.execute("SELECT * FROM calendar_events WHERE meeting_id IS NULL AND start_at <= ?"
                          " ORDER BY id", (started,)):
        events.setdefault((r["ical_uid"], r["start_at"]), dict(r))
    if not events:
        return 0
    taken = {r[0] for r in conn.execute("SELECT DISTINCT meeting_id FROM calendar_events WHERE meeting_id IS NOT NULL")}
    meetings = {r["id"]: dict(r) for r in conn.execute(
        "SELECT id, title, date, start_time, attendees FROM meetings WHERE date IS NOT NULL")}
    by_doc = {r["external_id"][5:]: r["meeting_id"] for r in conn.execute(
        "SELECT external_id, meeting_id FROM meeting_notes WHERE external_id LIKE 'gdoc:%' AND meeting_id IS NOT NULL")}
    pairs = []  # (score, instance, meeting id)
    for key, ev in events.items():
        for d in json.loads(ev["doc_ids"]):
            mid = by_doc.get(d)
            if mid in meetings and _close(ev["date"], meetings[mid]["date"]):
                pairs.append((10.0, key, mid))
        ev_min, ev_words = _minutes(ev["start_time"]), _words(ev["title"])
        ev_people = set(json.loads(ev["attendees"]))
        for m in meetings.values():
            if m["date"] != ev["date"]:
                continue
            m_min = _minutes(m["start_time"])
            if m_min is not None and ev_min is not None and abs(m_min - ev_min) > 60:
                continue
            words = _words(m["title"])
            title = len(ev_words & words) / max(1, min(len(ev_words), len(words))) if ev_words and words else 0
            people = {a.lower() for a in json.loads(m["attendees"])}
            shared = len(ev_people & people) > 0 or any(
                p.split("@")[0] in a.lower() for p in ev_people for a in people if "@" not in a)
            timed = m_min is not None and ev_min is not None
            if title >= 0.34 or (shared and timed):
                pairs.append((title + (0.5 if shared else 0) + (0.3 if timed else 0), key, m["id"]))
    linked, done = 0, set()
    with transaction(conn):
        for _, key, mid in sorted(pairs, key=lambda p: -p[0]):
            if key in done or mid in taken:
                continue
            conn.execute("UPDATE calendar_events SET meeting_id = ? WHERE ical_uid = ? AND start_at = ?", (mid, *key))
            done.add(key)
            taken.add(mid)
            linked += 1
    return linked


def missing_notes(conn, days: int = 7) -> list[dict]:
    """Meetings that happened but whose notes Watson hasn't received."""
    from watson.core import users
    cond, args = users.visible("s.owner")
    now_utc = datetime.now(UTC)
    lo = (now_utc - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    hi = (now_utc - GRACE).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = conn.execute(
        "SELECT e.*, s.locator AS account FROM calendar_events e JOIN sources s ON s.id = e.source_id"
        f" WHERE e.end_at BETWEEN ? AND ? AND s.enabled = 1 AND {cond} AND NOT EXISTS ("
        "   SELECT 1 FROM calendar_events x WHERE x.ical_uid = e.ical_uid AND x.start_at = e.start_at"
        "   AND (x.meeting_id IS NOT NULL OR x.dismissed_at IS NOT NULL))"
        " ORDER BY e.start_at DESC", (lo, hi, *args)).fetchall()
    seen, out = set(), []
    for r in rows:
        if (r["ical_uid"], r["start_at"]) in seen:
            continue
        seen.add((r["ical_uid"], r["start_at"]))
        out.append({**dict(r), "attendees": json.loads(r["attendees"]), "recurring": bool(series_key(r["event_id"]))})
    return out


def series_key(event_id: str) -> str | None:
    """Instances of a recurring event have ids like '<series>_20261116T034500Z'."""
    return event_id.rsplit("_", 1)[0] if re.search(r"_\d{8}(T\d{6}Z)?$", event_id) else None


def dismiss(conn, event_id: int, series: bool = False) -> None:
    """'No notes needed' for one meeting, or for every meeting of its recurring
    series (remembered on the account, so future instances are skipped too)."""
    row = conn.execute("SELECT * FROM calendar_events WHERE id = ?", (event_id,)).fetchone()
    if not row:
        return
    with transaction(conn):
        conn.execute("UPDATE calendar_events SET dismissed_at = ? WHERE ical_uid = ? AND start_at = ?",
                     (now(), row["ical_uid"], row["start_at"]))
        key = series_key(row["event_id"]) if series else None
        if key:
            conn.execute("UPDATE calendar_events SET dismissed_at = ? WHERE dismissed_at IS NULL"
                         " AND substr(event_id, 1, ?) = ?", (now(), len(key) + 1, key + "_"))
            src = conn.execute("SELECT config FROM sources WHERE id = ?", (row["source_id"],)).fetchone()
            cfg = json.loads(src["config"])
            cfg["skip_series"] = sorted(set(cfg.get("skip_series", [])) | {key})
            conn.execute("UPDATE sources SET config = ? WHERE id = ?", (json.dumps(cfg), row["source_id"]))


def for_meeting(conn, meeting_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM calendar_events WHERE meeting_id = ? ORDER BY id LIMIT 1", (meeting_id,)).fetchone()
    return {**dict(r), "attendees": json.loads(r["attendees"])} if r else None
