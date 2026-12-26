---
project: Watson
repo: Watson
updated: 2026-12-26
task_files:
  - tasks/mcp.md: MCP server, claude.ai connector and morning overview
  - tasks/sources.md: New source adapters (Gmail, Drive, WhatsApp)
  - tasks/ops.md: Cloudflare, Access, webhooks and deployment
---

## In progress

- [ ] Docs in Watson: pilot on 8apps/gws-addons, then switch docs on for the next repos one at a time · priority: high · tags: docs
  - Built: repo docs/ pages (default branch, read-only), pages written in Watson (editor with autosave, nesting, versions, private pages), search, sidebar layout, MCP search_docs / list_docs / get_doc / add_doc / update_doc
- [ ] Docs: links between pages and tasks (a page mentioning a task ID shows on the task) · tags: docs
- [ ] Docs: Google Drive docs and meeting minutes as pages · tags: docs

## To do

- [ ] Switch Docs on for Watson's own repo once the docs/ move is pushed · tags: docs

## Blocked

## Deferred

## Done

- [x] Watson's own docs in the watson-docs format: CLAUDE.md facts moved to docs/ (17 docs, 5 decision records), front page README · tags: docs · done: 2026-12-26
- [x] watson-docs skill: one docs/ format for every repo (frontmatter, index, types, decisions, setup steps) · tags: docs · done: 2026-12-26
- [x] Email catch-up after Watson was offline: the missed hours include archived, unlabelled mail · done: 2026-12-15
- [x] Companies above projects (Kreg, 8apps, SimplifyS): access per company, general project for company-level work, header/Projects/Settings grouping, MCP · done: 2026-12-14
- [x] Email: forwards sent as material for another thread from the same sender are listed in that task's details (not tasks); SF-664..667 folded into SF-663 · done: 2026-12-13
- [x] Sheets import due dates from due / deadline / target columns (agreed before proposed; never end dates) · done: 2026-12-13
- [x] Sheets source reads Excel files in Drive (named / active tab, dates, header below a title); Origin linked to the Vantage issue register · done: 2026-12-13
- [x] Logged date on every task (source date or the day added; editable, optional) · done: 2026-12-09
- [x] Sheets: lettered rows (SF512A) become subtasks of their base row; backfilled 129 · done: 2026-12-04
- [x] tasks.set_parent + MCP update_task(parent=); one-off check grouped 41 steps as subtasks, merged 3 duplicates · done: 2026-12-04
- [x] Free-text sources group steps of one piece of work as subtasks (matching parts) · done: 2026-12-04
- [x] Inbox: delete false tasks (row bin and Delete selected), discard meeting / WhatsApp items · done: 2026-12-04
- [x] Email task links open Gmail with ?authuser= (path form 404s when the account is not signed in) · done: 2026-12-04
- [x] Needs review merged into the Inbox: project per item, project filter, inline and bulk decisions · done: 2026-12-02
- [x] Board and List merged into one Tasks view with a Board | List switch and shared filters · done: 2026-12-02
- [x] Delete button on Board cards · done: 2026-12-02
- [x] watson-tasks skill: one central TASKS.md format for every repo · done: 2026-12-01
- [x] Header Sync syncs only the picked project · done: 2026-11-30
- [x] Task tags (ios / android / web...): board, list, task page, MCP and TASKS.md `tags:` · done: 2026-11-30
- [x] Inline subtasks on Board cards and List rows · done: 2026-11-29
- [x] Subtasks: add and tick them on the task page, progress on board cards · done: 2026-11-29
- [x] Priority shown as a coloured left edge on cards and rows · done: 2026-11-29
- [x] Board header shows the picked project's logo and name · done: 2026-11-29
- [x] Project picker in the top bar, remembered across pages · done: 2026-11-29
- [x] Inbox triage page: move tasks to projects one by one, in bulk, or from AI suggestions · done: 2026-11-29
- [x] Done tasks no longer show as overdue · done: 2026-11-29
- [x] Move Activity & logs into Settings · done: 2026-11-29
- [x] Settings split into tabs: People & access, Google, Code hosts, Claude, General · done: 2026-11-29
- [x] Enable or disable projects per person; the owner sees all projects · done: 2026-11-29
- [x] Multi-user: people in Settings, changes recorded per person, private Inbox and meetings · done: 2026-11-29
- [x] Give Sanchit access to the board and his own Claude connector · done: 2026-11-29
- [x] Compact board layout, folded secondary details, readable Activity page · done: 2026-11-29
- [x] Auto-archive tasks a week after they are marked done · done: 2026-11-29
- [x] Review the Tailwind board redesign on laptop and phone · priority: high · done: 2026-11-29
- [x] Data store, core logic and CLI · done: 2026-11-28
- [x] Git source with mirrors, 10-minute fetch, hash check, TASKS.md parser, AI fallback and dedup · done: 2026-11-28
- [x] Project-specific task IDs · done: 2026-11-28
- [x] Show Watson by name in App Background Activity · done: 2026-11-28
- [x] Board web app · done: 2026-11-28
- [x] Cloudflare Tunnel and Access for watson.awade.sh with in-app JWT check · done: 2026-11-29
- [x] Board redesign with Tailwind CSS · done: 2026-11-29
- [x] Set up task management for the Watson repo · done: 2026-11-29
- [x] GitLab repos as a task source · done: 2026-11-29
- [x] Project URLs and logos: discovered from repos, favicon shown in the board · done: 2026-11-29
- [x] Tasks removed from their repo: Mark done / Keep open / Archive in review · done: 2026-11-29
