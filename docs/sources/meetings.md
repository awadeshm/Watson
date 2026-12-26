---
title: Meeting notes and minutes
type: overview
summary: How meeting notes reach Watson (MCP, Google accounts, the collector hook), become one meeting and tasks, and get shareable minutes.
tags: sources, meetings
status: current
updated: 2026-12-26
---

# Meeting notes and minutes

Code: `watson/sources/meetings.py` (migration 015 for minutes). Push-based and
append-only.

## How notes arrive

- MCP `add_meeting_notes`: notes pasted into Claude, and Claude Meetings
  summaries (the routine in [claude-ai.md](../claude-ai.md)).
- Google accounts: Gemini notes docs and meeting-notes emails
  ([google-accounts.md](google-accounts.md)).
- The Workspace collector at `/hooks/meetings` (Bearer `WATSON_INGEST_TOKEN`;
  404 while unset).

## Processing

Notes are stored as `meeting_notes` (pending) and processed by the scheduler
(or inline for MCP). One AI call decides:

- whether it's meeting notes;
- which meeting it belongs to (meetings from the surrounding days are offered,
  so Gemini + Claude + email copies of one call become one `meetings` row);
- the action items with owner (me → task; other → recorded only; unclear →
  `meeting_item` review, Add / Skip) and project key (else Inbox).

Each meeting has its own `sources` row (kind `meeting`, not polled), and items
go through `matching.reconcile(removals=False)`, so repeats and tasks already
tracked in that project are matched, not duplicated. Failed notes retry up to
3 times. Meetings and notes are private to whoever brought them in.

## Minutes

After notes are processed the meeting gets `minutes_status = pending`. The
scheduler (`meetings.write_pending_minutes`, 3 per pass) writes shareable
plain-text minutes from all its notes in one AI call: title, date, attendees,
summary, discussion, decisions, action items with owners, next steps; no task IDs.

The meeting page shows them editable (Save edits → `minutes_edited`, never
overwritten by new notes; Rewrite re-queues), with Copy and Email… (a mailto:
link; the person picks the recipients). MCP get_meeting returns `minutes`;
Claude drafts the email, never sends it.

## Board

Meetings: a read-only list and detail page. Past meetings with no notes show on
Today ([google-accounts.md](google-accounts.md#calendar)).
