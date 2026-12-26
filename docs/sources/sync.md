---
title: How a sync works
type: overview
summary: The source adapter contract (check, extract), how reconcile matches items to tasks across sources, and what triggers a sync.
tags: sources, sync
status: current
updated: 2026-12-26
---

# How a sync works

Each source kind is a module in `watson/sources/`. Adding a source means
writing a `SourceAdapter` (`sources/base.py`) and registering it in
`sources/registry.py`; the core doesn't change. The kinds today: `git`
([git.md](git.md)), `gsheet` ([sheets.md](sheets.md)), `google`
([google-accounts.md](google-accounts.md), [email-tasks.md](email-tasks.md)),
`meeting` ([meetings.md](meetings.md)), `whatsapp` ([whatsapp.md](whatsapp.md)).

## The steps

A sync (`sync.sync_source`) is:

1. `adapter.check()`: cheap change detection. Returns None if nothing
   task-related changed; then no AI runs (the run is logged as `skipped`).
2. `adapter.extract()`: snapshot → `SourceItem`s (parser or AI).
3. `matching.reconcile()`:
   - Exact fingerprint match against this source's `task_links`.
   - Leftovers go to one AI call that also sees open tasks of the same project
     from other sources and manual tasks (cross-source dedup). Confidence
     ≥ 0.8 links; 0.5–0.8 creates the task plus a `possible_duplicate` review.
   - Unmatched links → `removed_from_source` review
     ([task-ownership.md](../task-ownership.md#tasks-gone-from-their-source)).
   - Tasks finished in the last 30 days are candidates too
     (`RECENT_DONE_DAYS`), so done work isn't raised again; a new mention
     never reopens them. Items with no project are matched against every project.
   - Free-text sources (WhatsApp, meetings, email: `reconcile(group=True)`) get
     "parts" from the same AI call: an item that is only a step of an open task
     or of another new item (confidence ≥ 0.8) becomes that task's subtask
     (`summary["grouped"]`), so one piece of work never becomes several tasks.
     Their extraction prompts also ask for one item per outcome with the steps
     in details. Task files (git, sheets) keep their own structure.
4. Snapshot + new content hash saved. All AI calls happen before the write
   transaction, so a failed run changes nothing and the next run retries.

Every run is logged in `runs`; on failure the last good data stays and
`sources.last_error` is shown on the board.

## Triggers

- Scheduler every 10 minutes (`WATSON_SYNC_INTERVAL`).
- On demand: `watson sync`, MCP `sync_now`, the board's Sync button. With a
  project picked in the header, Sync checks only that project's repos
  (`sync.sync_project`, also `sync_now(project)`).
- GitHub push webhook at `/hooks/github` (enabled by
  `WATSON_GITHUB_WEBHOOK_SECRET` in `.env`; a push syncs only that repo,
  `sync.sync_locator`).

## GitHub webhooks

`sources/ghhooks.py` adds the webhooks itself on a GitHub repo's first sync,
with Awadesh's gh login (needs the `admin:org_hook` scope): one org webhook per
org (covers new repos too), a repo webhook for repos under a personal account.
Recorded in `sources.config.webhook`, failures in `webhook_error` (retried
daily). Covered repos are polled only hourly (`WATSON_GITHUB_POLL_INTERVAL`) as
a safety net; GitLab repos and Google accounts keep the 10-minute check. Watson
never deletes hooks.

## Busy sources

A source can raise `SourceBusy` (e.g. a Gmail quota 403 / 429): the run is
skipped and retried next pass, and only becomes a source error after 2 h
without a good sync (`sync.BUSY_GRACE`).
