---
title: Data model
type: reference
summary: "The tables in watson.db and what their main fields mean: projects, sources, tasks (statuses, tags, logged date, subtasks, assignee), links, snapshots, runs, activity, reviews, docs."
tags: architecture, database
status: current
updated: 2026-12-26
---

# Data model

The schema lives in `watson/migrations/` (`001_init.sql` first, then one file
per change). Who may change which task field is in
[task-ownership.md](task-ownership.md); people, companies and visibility in
[people-and-access.md](people-and-access.md).

## Tables

| Table | What it holds |
|---|---|
| `projects` | One row per project. `url` (+ `url_source` me\|watson; Watson never replaces mine), `icon` (file in `data/icons/`), `key` (task ID prefix, 2–6 chars), `type` client\|paying\|own_product\|personal, `priority` urgent\|high\|medium\|low, `context` (deliverables, promised timelines), `company_id`, `owner` + `is_inbox` (private Inboxes). |
| `sources` | One row per source instance: `kind` (adapter), `locator`, `project_id` (NULL for cross-project sources like a mailbox), `config` (JSON, incl. the confirmed task-file list, `docs` switch), `state` (JSON cursor), health fields (`last_error`, `last_success_at`). |
| `tasks` | The tasks (fields below). |
| `task_links` | Task ↔ source item: ref, source title, fingerprint, raw. Sources have no IDs; this maps tasks to where they appear. |
| `task_aliases` | Old task IDs (after a move or a key change) that still resolve. |
| `snapshots` | Raw source content, stored only when the content hash changes. |
| `runs` | Every sync and AI run. |
| `activity` | Every change: actor me\|watson, via, user. |
| `reviews` | The review queue shown in the Inbox under To decide. |
| `users`, `project_members`, `companies`, `company_members` | People and access ([people-and-access.md](people-and-access.md)). |
| `meeting_notes`, `meetings` | [sources/meetings.md](sources/meetings.md). |
| `calendar_events` | [sources/google-accounts.md](sources/google-accounts.md). |
| `email_threads` | [sources/email-tasks.md](sources/email-tasks.md). |
| `whatsapp_chats` | [sources/whatsapp.md](sources/whatsapp.md). |
| `docs`, `doc_versions`, `docs_fts` | [docs-feature.md](docs-feature.md). |
| `oauth_clients`, `oauth_codes`, `oauth_tokens` | [mcp-server.md](mcp-server.md). |

## Tasks

| Field | Meaning |
|---|---|
| `status` | `todo` · `in_progress` · `to_deploy` (migration 020: built, waiting to be deployed; a Board column; TASKS.md `## To deploy`; ranks between in_progress and done) · `blocked` · `deferred` · `done` · `archived`. |
| `title`, `details` | Kept in sync with the primary source (`source_id`). |
| `priority`, `due_date`, `planned_date`, `blocked_reason`, `effort_hours`, `notes`, `project_id` | Become the person's once set ([task-ownership.md](task-ownership.md)). |
| `tags` | Migration 012. JSON array of lower-case labels (`ios`, `web`, ...), free-form per task; `tasks.normalize_tags` cleans input ("iOS, #Web" → `["ios", "web"]`). User-owned: TASKS.md `· tags:` sets them until a person edits them (only a source that states tags may set or clear them). `list_tasks(tag=)` filters, `tags_in_use()` lists tags with counts. |
| `logged_on` | Migration 018. The day a task was raised, IST date. Every new task gets one: the source's date when it knows it (`SourceItem.logged_on`: meeting date, WhatsApp message date from the AI's `asked_on`, email's latest message), else today. User-owned and optional (a person may change or clear it; sources set it only at creation). |
| `parent_id` | Migration 010. Subtasks, one level deep, always in the parent's project (`add_task(parent=...)`); they are ordinary tasks with their own IDs. Moving a parent moves its subtasks; moving a subtask alone detaches it. |
| `assignee` | Migration 016. User-owned; sources set it via `SourceItem.assignee` (None = the source doesn't say). Several names are stored joined with "/" (`tasks.split_assignees` normalizes "Sushma/ Bhaskar", "A, B"); none = mine. "Mine" = unassigned or the assignee names me by first name (`tasks.mine_condition`; "Awadesh/Sushma" counts). |
| `completed_at` | When it was finished; auto-archive counts from it. Imported Done tasks take it from the file's `· done: YYYY-MM-DD`. |
| `removed_from_source` | 1 when the task is gone from its source ([task-ownership.md](task-ownership.md)). |
| `deleted_at` | Tombstone (migration 017). |
| `source_id`, `source_url`, `last_seen_at` | The primary source and where the task appears there. |

`tasks.id` is internal only and never shown; people see `<project key>-<number>`
([task-ownership.md](task-ownership.md#task-ids)).
