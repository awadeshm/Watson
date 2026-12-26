---
title: Task ownership, IDs and deletion
type: reference
summary: Which task fields Watson keeps in sync and which become a person's, actors and the activity log, auto-archive, deleting with Undo, tasks gone from their source, and task IDs.
tags: tasks, ownership
status: current
updated: 2026-12-26
---

# Task ownership, IDs and deletion

Code: `watson/core/tasks.py`, `watson/model.py`. The rules are covered by the
ownership tests in `tests/`.

Watson is the source of truth: repo task files (and mail, notes, chats) are
inputs, and a person's decisions in Watson outrank anything a source says
later ([decision](decisions/2026-11-29-watson-is-the-source-of-truth.md)).

## Actors

Every write carries an `Actor`: `me(via)` for anything a person does (board,
chat via MCP, CLI) and `watson(via)` for automated changes (`via` is the adapter
kind, e.g. `git`). The activity log records both, plus `activity.user`: the
current person for `me` changes, the owner for automated ones (and CLI /
scheduler). History on the board shows who made each change (`who` macro: "You" or the
person's first name).

## Who owns which field

- Watson creates tasks and keeps `title`, `details`, `source_id`, `source_url`
  and `last_seen_at` in sync with the source.
- `status`, `priority`, `due_date`, `planned_date`, `blocked_reason`,
  `effort_hours`, `notes`, `project_id` (plus `tags`, `assignee`, `logged_on`)
  become a person's once they set them (`tasks.user_fields`). Watson never
  overrides them.
- Exception: Watson may move a status a person set **forward** on source
  evidence (rank: todo / deferred / blocked < in_progress < to_deploy < done).
- Watson never sets or leaves `archived` (except auto-archive below), and never
  writes `notes` or `planned_date`.
- Watson's rejected changes are dropped silently (they recur on every scan).
- Only the task's primary source (`tasks.source_id`) may change its title or
  details or clear fields; other sources only add evidence (e.g. status forward).
- Board edit forms send only the fields that changed, so only those become a
  person's.

## Auto-archive

A standing rule of Awadesh's: tasks Done for 7+ days, counted from
`completed_at`, are archived by `tasks.auto_archive` on each scheduler pass
(actor watson/auto-archive). `WATSON_AUTO_ARCHIVE_DAYS`, 0 = off.

## Deleting

Watson never deletes tasks; only a person does (migration 017,
[decision](decisions/2026-12-02-deletes-are-tombstones.md)).

- Delete on the task page, the List's trash button or MCP `delete_task`
  (`tasks.delete_task`, a person only, subtasks too) sets `tasks.deleted_at`:
  hidden from every read (`get_task`, `list_tasks`, refs, counts), open reviews
  resolved.
- The row and its `task_links` stay as a tombstone: reconcile keeps matching
  the source item to it and does nothing (no update, no "removed" review), so a
  sheet, repo or chat can't bring it back.
- Undo: every board delete shows a toast with **Undo** for 8 s (also after the
  task page's redirect, via sessionStorage) → `/api/tasks/<ref>/restore`
  (`tasks.restore_task`: the task, the subtasks deleted with it (same
  `deleted_at`), and the reviews that delete closed). Inbox bulk delete also
  un-skips meeting / WhatsApp items (`reviews.unskip`). Later restores:
  `tasks.restore_task` from the CLI or Python.

## Tasks gone from their source

A task missing from its source gets `removed_from_source = 1` and a
`removed_from_source` review: the person chooses Mark done, Keep open or
Archive. Closing the task anywhere (done / archived) clears the review. A task
already Done is only flagged. If it reappears in the source, the flag and the
review clear.

## Task IDs

- Project-specific: `<project key>-<number>` (e.g. `PE-12`), numbered per
  project via `projects.next_task_number`, never reused.
- Moving a task to another project gives it the next number there; its old ID
  (and old IDs after a project key change) stays in `task_aliases` and still
  resolves. Resolve IDs with `core.tasks.resolve_ref`.
- `tasks.id` is internal only; never shown.
- Tasks without a project go to the acting person's Inbox project (key `IN`).
- Sources have no IDs; `task_links` maps tasks to where they appear in sources.
