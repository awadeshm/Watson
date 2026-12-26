---
title: Tasks from emails
type: overview
summary: "How Watson turns actionable email threads into tasks: which mail it reads, the AI triage, supporting emails, follow-ups and what it never treats as a task."
tags: sources, email, google
status: current
updated: 2026-12-26
---

# Tasks from emails

Code: `watson/sources/emailtasks.py` (migration 013). Read-only: nothing is
sent or changed in Gmail.

## Turning it on

Per Google account, off by default. Settings → Google turns it on from a date
(`sources.config.email_tasks_since`); mail before it is never read.

## Which mail

- Each Google check lists inbox mail since that date (no promotions / social)
  and marks threads with a new message `pending` in `email_threads`.
- After a gap (Watson offline > 1 h since the last pass) the missed hours also
  list mail already archived without a user label
  (`{in:inbox has:nouserlabels}`, paged up to 500), so mail read and archived
  meanwhile is still triaged.

## Triage

The scheduler sends each whole thread (quoted history stripped) to one AI call:
actionable (bug, feature request, account / billing / refund, a question
awaiting our reply, a partner request) or not.

- Actionable → a task via `matching.reconcile` with the account's source
  (dedup; project from the AI, else the owner's Inbox; a link to the Gmail
  thread). Tasks are the account owner's.
- Later messages update the task's details and move it to Done when the thread
  shows it's handled.
- New mail on a thread whose task was deleted is ignored (no AI call).

## Supporting emails

The same sender's other threads from within 2 days go into the prompt (with the
task each became). A thread that is only material for one of them (a forwarded
sample, reference or input with no request of its own) gets `part_of` and is
not a task:

- It is kept on its `email_threads` row (`result.material`, `task_id` = the
  main task) and listed under "Supporting emails:" in the main task's details
  (label, one line, Gmail link; `_with_material`, kept when the main thread
  rewrites the details).
- If the main task is from another source, the material becomes its subtask instead.
- A thread whose related one isn't triaged yet waits once.

Task pages make URLs in details clickable (`urlize`).

## Never tasks

- Automated delivery or monitoring alerts (SES bounces, suppression notices,
  uptime alerts), unless a person writes about the problem.
- Meeting-notes emails (Gemini's, or a thread the meeting pipeline took as
  notes): the meeting pipeline makes one task per action item, each in its own
  project ([meetings.md](meetings.md)).
