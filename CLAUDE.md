# Watson

Watson is Awadesh's work assistant, shared with a few people (Sanchit). It runs on the Mac Mini at
`~/KrankyKoder/watson`, collects tasks from sources (v1: GitHub repos, plus
manual tasks), keeps them in one SQLite database, and serves them through a
board web app and a remote MCP server used from claude.ai.

The name "watson" is used everywhere: folder, `data/watson.db`, launchd labels
(`com.watson.service`, `com.watson.cloudflared`), service names.

## Architecture

```
 sources (adapters)        AI layer                core                  interfaces
 ┌──────────────┐   ┌────────────────────┐   ┌──────────────────┐   ┌───────────────────────┐
 │ git (v1)     │──▶│ claude -p --output │──▶│ projects / tasks │◀──│ board (FastAPI+HTML)  │
 │ gmail  later │   │ -format json       │   │ ownership rules  │   │ watson.awade.sh       │
 │ gdrive later │   │ interpret + dedup  │   │ reviews/activity │◀──│ MCP server (HTTP)     │
 │ whatsapp ... │   └────────────────────┘   └────────┬─────────┘   │ watson-mcp.awade.sh   │
 └──────────────┘                                     │             └───────────────────────┘
                                               data/watson.db             ▲ Cloudflare Tunnel
```

1. **Data store**: `data/watson.db` (SQLite, WAL). The single master copy.
   Schema in `watson/migrations/NNN_*.sql`, applied in order on connect via
   `PRAGMA user_version`. Never edit an applied migration; add a new file.
2. **Watson service**: one always-on process under launchd. It runs the source
   scheduler, the AI processing, the board and the MCP server.
3. **AI layer**: Claude Code headless (`claude -p ... --output-format json`).
   Auth: `CLAUDE_CODE_OAUTH_TOKEN` in `.env` (from `claude setup-token`, about a
   year, on the Claude subscription; never `ANTHROPIC_API_KEY`) and
   `WATSON_CLAUDE_TOKEN_DATE` (when it was made). Settings → General shows its status
   and the renewal steps; from 30 days before expiry a banner (owner) and
   get_open_work's source_errors remind me (`agenda.claude_token`).
   Used to interpret sources that don't follow the TASKS.md standard and to
   match tasks across scans/sources when wording changes. Never used when a
   cheap check says nothing changed.
4. **Interfaces**: board web app and remote MCP connector, both published via
   one Cloudflare Tunnel. Tailscale is admin access only; Watson never
   depends on it.

### Layout

```
watson/
  config.py        paths (data/, repos/, logs/), timezone (Asia/Kolkata), .env loading
  db.py            connect(), migrate(), transaction(), now() (UTC), today() (IST)
  model.py         statuses, project types, priorities, Actor, ownership field sets
  core/            ALL reads/writes of watson.db go through here
    projects.py    projects + sources (linked repos)
    tasks.py       tasks + ownership rules (watson_may_set)
    reviews.py     review queue, shown in the Inbox (archive/keep, task files, duplicates, unclear items)
    activity.py    activity log (actor me|watson, via board|mcp|cli|git|...)
    runs.py        run log for every sync / AI run
    oauth.py       OAuth 2.1 server for the MCP connector (clients, codes, tokens; hashes only)
    users.py       people (owner + members), the current user (contextvar), visibility
  sources/         pluggable source adapters
    base.py        SourceAdapter contract (check -> extract), SourceItem, Snapshot
    registry.py    kind -> adapter; register new adapters here
    git.py         GitHub repos: bare mirrors, fetch + blob-hash check, TASKS.md or AI
    tasksmd.py     TASKS.md parser
    matching.py    reconcile items <-> tasks: fingerprint, then AI; removed -> review
    sync.py        sync_source / sync_all / sync_locator (webhook); run log, locks
    ghhooks.py     GitHub push webhooks: added via gh per org (or repo), hourly safety-net polling
    projectmeta.py project website (mine > TASKS.md `url:` > AI picks from URLs in the repos,
                   weekly) and logo (apple-touch-icon / favicon -> data/icons/, /icons/<file>)
  core/agenda.py   Today / This week buckets, source health (board + MCP)
  web/             board web app (served by service.py)
    routes.py      pages (Jinja) + /api JSON writes (need X-Watson: 1 header)
    oauth.py       OAuth endpoints: metadata, /oauth/register, /oauth/authorize (consent), /oauth/token
    auth.py        host/access guard: localhost, board (Access JWT), MCP host (MCP paths only)
    templates/     base.html, _macros.html, one template per view
    tailwind.css   Tailwind v4 source (components: .surface .btn .input .chip ...)
    static/        app.css (built from tailwind.css, committed), app.js (vanilla: drag, forms)
  core/docs.py     docs: pages per project (repo docs/ folders + pages written in Watson), search
  ai.py            claude -p wrapper: ask_json(prompt, schema), no tools
  mcp_server.py    remote MCP server (MCP SDK 2.x MCPServer): tools -> watson.core as me('mcp')
  service.py       always-on process: scheduler thread + FastAPI app (127.0.0.1:8766)
  logs.py          data/logs/watson.log
  migrations/      NNN_name.sql
  cli.py           `watson` admin CLI (acts as me, via 'cli')
deploy/            launchd installers (install-service.sh), install-skills.sh
skills/            Claude Code skills shared by all repos (watson-tasks: TASKS.md format; watson-docs: docs/ format); README = install/refresh per machine
Watson.app/        generated by deploy/install-service.sh (gitignored): a minimal
                   app bundle (id com.watson) whose launcher runs the service or
                   tunnel, so macOS lists the background items as "Watson"
tests/             pytest; run `.venv/bin/pytest -q`
data/              gitignored: watson.db, repos/ (mirrors), logs/
```

## Rules that must hold everywhere

- **Every interface goes through `watson.core`.** No SQL in the board, MCP
  server or adapters, so ownership rules, dedup and the activity log always apply.
- **Actors.** Every write carries an `Actor`: `me(via)` for anything a person
  does (board, chat via MCP, CLI) and `watson(via)` for automated changes (via
  is the adapter kind, e.g. `git`). The activity log records both, plus
  `activity.user`: the current person for `me` changes, the owner for automated
  ones (and CLI / scheduler).
- **People** (`core/users.py`, migration 008). The owner is `WATSON_OWNER_EMAIL`
  (name `WATSON_OWNER_NAME`); members are added in Settings → People (or
  seeded from `WATSON_BOARD_USERS` at startup). `web/auth.py` sets the current
  user per request (Access JWT on the board, the OAuth grant's email on /mcp);
  no current user = the system, which sees everything.
  - Project access (migration 009, `project_members`): the owner sees every
    shared project; a member sees only projects enabled for them (Settings →
    People, or a project's People fold; `users.set_project_access`). New
    projects start hidden from members. `users.project_visible(alias)` is the
    SQL condition every project/task read uses.
  - **Companies** (migration 019, `core/companies.py`): a level above projects (Kreg, 8apps,
    SimplifyS). `projects.company_id`; `company_members` see every project of the company
    (`project_visible` checks it next to `project_members`); `companies.team` = names tasks may be
    assigned to who have no board access. Each company has a **general project** (`<name> (general)`,
    key = company key, `general_project_id`) for company-level work: sales conversations, admin.
    Settings → Companies (create, members, team, add/remove projects); Settings → People's access grid is grouped
    by company, with an "All of <company>" switch per member (company membership: every project ticked, incl. future ones); project Edit has a Company
    select. Header picker: companies as groups with "All of X" (`?project=@<slug>`, scope `id` = list
    of project ids; `list_tasks`/`tags_in_use` take a list). Projects page grouped by company. A Google
    account's company (`config.default_company`, Settings → Google) receives its emails no project
    fits (general project, else Inbox). AI project prompts show each project's company.
    MCP: list_companies; list_projects shows company; get_open_work / search_tasks take a company.
  - Each person has a **private Inbox** (`projects.owner`,
    `is_inbox`; owner: "Inbox" `IN`, members: "Inbox (Name)" `IN<initial>`);
    "Inbox"/"IN" resolves to the acting person's own.
  - Meeting notes and meetings are private to whoever brought them in
    (`meeting_notes.user`, `meetings.owner`); Google accounts are their
    connector's (`sources.owner`); `meeting_item` reviews have `reviews.user`.
  - Reads go through `users.visible(...)` in core (`get_project`,
    `list_projects`, `get_task`, `list_tasks`, reviews, meetings, activity,
    calendar missing notes): someone else's private rows behave as if absent.
  - Owner only: Settings (Google accounts, code hosts, connectors, People, project access).
  - "Mine" fields (`user_fields`) mean set by a person, any person.
- **Ownership** (`core/tasks.py`):
  - Watson creates tasks and keeps `title`, `details`, `source_id`,
    `source_url` and `last_seen_at` in sync with the source.
  - `status, priority, due_date, planned_date, blocked_reason, effort_hours,
    notes, project_id` become mine once I set them (listed in
    `tasks.user_fields`). Watson never overrides them.
  - Exception: Watson may move a status I set **forward** on source evidence
    (rank: todo/deferred/blocked < in_progress < done).
  - Watson never sets or leaves `archived` (one exception below), and never
    writes `notes` or `planned_date`.
  - Auto-archive (my standing rule): tasks Done for 7+ days, counted from
    `completed_at`, are archived by `tasks.auto_archive` on each scheduler pass
    (actor watson/auto-archive). `WATSON_AUTO_ARCHIVE_DAYS`, 0 = off. Imported
    Done tasks take `completed_at` from the file's `· done: YYYY-MM-DD`.
  - Watson's rejected changes are dropped silently (they recur on every scan).
- **Watson is the source of truth.** Repo task files (and later mail, notes,
  chats) are inputs; my decisions in Watson outrank anything a source says later.
- **Watson never deletes tasks; only I do** (migration 017). Delete on the task
  page, the List's trash button or MCP `delete_task` (`tasks.delete_task`, a person
  only, subtasks too) sets `tasks.deleted_at`: hidden from every read (`get_task`,
  `list_tasks`, refs, counts), open reviews resolved. The row and its `task_links`
  stay as a tombstone: reconcile keeps matching the source item to it and does
  nothing (no update, no "removed" review), so a sheet / repo / chat can't bring it
  back. Undo: every board delete shows a toast with **Undo** for 8 s (Gmail-style; after the task page's redirect too,
  via sessionStorage) -> `/api/tasks/<ref>/restore` (`tasks.restore_task`: the task, the subtasks deleted with it
  (same `deleted_at`), and the reviews that delete closed); Inbox bulk delete also un-skips meeting / WhatsApp
  items (`reviews.unskip`). Later restores: `tasks.restore_task` from the CLI / Python. A task missing from its source gets
  `removed_from_source = 1` and a `removed_from_source` review: I choose Mark
  done, Keep open or Archive. Closing the task myself anywhere (done/archived)
  clears the review. A task already Done is only flagged. If it reappears in
  the source, the flag and the review clear.
- **Never write to repos.** Watson reads mirrors in `data/repos/` only and
  never touches working copies in `~/KrankyKoder/*`.
- **Task IDs are project-specific**: `<project key>-<number>` (e.g. `PE-12`),
  numbered per project via `projects.next_task_number`, never reused. Moving a
  task to another project gives it the next number there; its old ID (and old
  IDs after a project key change) stays in `task_aliases` and still resolves.
  `tasks.id` is internal only; never show it. Tasks without a project go to
  the Inbox project (key `IN`). Resolve IDs with `core.tasks.resolve_ref`.
  Sources have no IDs; `task_links` maps tasks to where they appear in sources.
- **Failures**: every run is logged in `runs`. On failure keep the last good
  data, set `sources.last_error`, and surface it on the board and in the
  morning overview.

## Data model (see `migrations/001_init.sql`)

- `projects`: url (+ url_source me|watson; Watson never replaces mine), icon
  (file in data/icons/), key (task ID prefix, 2-6 chars), type `client|paying|own_product|personal`, priority
  `urgent|high|medium|low`, context (deliverables, promised timelines).
- `sources`: one row per source instance: `kind` (adapter), `locator`,
  `project_id` (NULL for cross-project sources like a mailbox), `config` (JSON,
  incl. my confirmed task-file list), `state` (JSON cursor), health fields.
- `tasks`: statuses `todo|in_progress|to_deploy|blocked|deferred|done|archived` (to_deploy, migration 020: built, waiting to be deployed; a Board column; TASKS.md `## To deploy`; rank between in_progress and done).
  `tags` (migration 012): JSON array of lower-case labels (`ios`, `web`, ...),
  free-form per task; `tasks.normalize_tags` cleans input ("iOS, #Web" ->
  `["ios", "web"]`). A user-owned field: TASKS.md `· tags:` sets them until a
  person edits them (only a source that states tags may set or clear them).
  `list_tasks(tag=)` filters, `tags_in_use()` lists tags with counts (filters
  and suggestions). Board: tag pills (`/board?tag=`, counted over the tasks the other filters and Mine / All leave: the open tasks picking the tag would show; closed ones only on a closed view); List: tag filter; chips
  `#tag` link to the filter; task and new-task forms have a tags input with
  one-click suggestions from the project's tags. MCP: add_task(tags),
  update_task(tags / add_tags / remove_tags), search_tasks(tag), get_project
  returns the project's tags.
  `logged_on` (migration 018): the day a task was raised, IST date. Every new task gets one:
  the source's date when it knows it (`SourceItem.logged_on`: meeting date, WhatsApp message
  date from the AI's `asked_on`, email's latest message), else today. User-owned and optional
  (a person may change or clear it; sources set it only at creation). Task page "Logged",
  List column (sortable), MCP `logged` on add_task / update_task.
  `parent_id` (migration 010): subtasks, one level deep, always in the parent's
  project (`add_task(parent=...)`); they are ordinary tasks with their own IDs.
  Moving a parent moves its subtasks; moving a subtask alone detaches it. The
  Board and List show top-level tasks (List also shows a subtask whose parent
  isn't listed); the done/total chip (or "+ Subtask" on hover) opens an inline
  panel to tick and add subtasks (`subs_toggle`/`subs_panel` macros,
  `[data-subs-host]` in app.js). The task page lists and adds them too.
- `task_links`: ID mapping task <-> source item (ref, source title, fingerprint, raw).
- `snapshots`: raw source content, stored only when the content hash changes.
- `runs`, `activity`, `reviews`.

## Source adapters

Each source kind is a module in `watson/sources/`. Adding a source (Gmail,
Google Drive meeting notes, WhatsApp Desktop DB read-only) means writing a
`SourceAdapter` and registering it in `registry.py`. The core doesn't change.

A sync (`sync.sync_source`) is:
1. `adapter.check()`: cheap change detection. Returns None if nothing
   task-related changed, and then no AI runs (run logged as `skipped`).
2. `adapter.extract()`: snapshot -> `SourceItem`s (parser or AI).
3. `matching.reconcile()`: exact fingerprint match against this source's
   `task_links`; leftovers go to one AI call that also sees open tasks of the
   same project from other sources/manual (cross-source dedup). Confidence
   >= 0.8 links; 0.5-0.8 creates the task plus a `possible_duplicate` review.
   Unmatched links -> `removed_from_source` review.
   Tasks finished in the last 30 days are candidates too (`RECENT_DONE_DAYS`), so done work isn't raised
   again; a new mention never reopens them. Items with no project are matched against every project.
   Free-text sources (WhatsApp, meetings, email: `reconcile(group=True)`) get "parts" from
   the same AI call: an item that is only a step of an open task or of another new item
   (confidence >= 0.8) becomes that task's subtask (`summary["grouped"]`), so one piece of
   work never becomes several tasks. Their extraction prompts also ask for one item per
   outcome with the steps in details. Task files (git, sheets) keep their own structure.
4. Snapshot + new content hash saved. All AI calls happen before the write
   transaction, so a failed run changes nothing and the next run retries.

Only the task's primary source (`tasks.source_id`) may change its title or
details or clear fields; other sources only add evidence (e.g. status forward).

### Meeting notes (`sources/meetings.py`)

Push-based, append-only. Notes arrive via MCP `add_meeting_notes` (I paste notes
into Claude; Claude Meetings summaries the same way) and, later, the Workspace
collector at `/hooks/meetings` (Bearer `WATSON_INGEST_TOKEN`; 404 while unset).
Stored as `meeting_notes` (pending) and processed by the scheduler (or inline for
MCP): one AI call decides if it's meeting notes, which meeting it belongs to
(meetings from the surrounding days are offered, so Gemini + Claude + email
copies of one call become one `meetings` row), and the action items with owner
(me -> task; other -> recorded only; unclear -> `meeting_item` review, Add/Skip)
and project key (else Inbox). Each meeting has its own `sources` row (kind
`meeting`, not polled) and items go through `matching.reconcile(removals=False)`,
so repeats and tasks already tracked in that project are matched, not duplicated.
Failed notes retry up to 3 times. Board: Meetings (read-only list + detail).
Minutes (MoM, migration 015): after notes are processed the meeting gets `minutes_status
= pending`; the scheduler (`meetings.write_pending_minutes`, 3 per pass) writes shareable
plain-text minutes from ALL its notes in one AI call (title, date, attendees, summary,
discussion, decisions, action items with owners, next steps; no task IDs). The meeting
page shows them editable (Save edits -> `minutes_edited`, never overwritten by new notes;
Rewrite re-queues), with Copy and Email… (mailto: I pick the recipients). MCP get_meeting
returns `minutes`; Claude drafts the email, never sends it.

### Google accounts (`sources/google.py`, `sources/calendar.py`)

Connected once per account in Settings (OAuth web client "Watson" in the
email-eddie Cloud project, published unverified; scopes gmail.readonly,
drive.readonly, calendar.readonly; refresh tokens in Keychain
`watson-google-<email>`, client secret `watson-google-client-secret`, read via
/usr/bin/security). Each account is a `google` source whose check() ingests new
Gemini notes docs and meeting-notes emails into the meeting pipeline (returns no
snapshot) and refreshes the last 14 days of calendar events into
`calendar_events`. `calendar.link` (each scheduler pass) ties event instances (iCalUID + start;
recurring instances share the iCalUID) to meetings, one instance per meeting
(attached Gemini doc within a day, else same day + start within 1 h + similar
title or shared attendees); `calendar.missing_notes` = past meetings with no notes (Today card,
MCP get_open_work), dismissable as "no notes needed".

### Tasks from emails (`sources/emailtasks.py`, migration 013)

Per Google account, off by default; Settings → Google turns it on from a date
(`sources.config.email_tasks_since`; mail before it is never read). Each Google
check lists inbox mail since then (no promotions/social) and marks threads with a
new message `pending` in `email_threads`; the scheduler sends each whole thread
(quoted history stripped) to one AI call: actionable (bug, feature request,
account/billing/refund, question awaiting our reply, partner request) or not.
Actionable -> a task via `matching.reconcile` with the account's source (dedup,
project from the AI else the owner's Inbox, link to the Gmail thread). Later
messages update the task's details and move it to Done when the thread shows it's
handled. The same sender's other threads from within 2 days go into the
prompt (with the task each became): a thread that is only material for one of them (a forwarded
sample, reference or input with no request of its own) gets `part_of` and is not a task: it is
kept on its `email_threads` row (`result.material`, `task_id` = the main task) and listed under
"Supporting emails:" in the main task's details (label, one line, Gmail link; `_with_material`,
kept when the main thread rewrites the details). If the main task is from another source, the
material becomes its subtask instead. A thread whose related one isn't triaged yet waits once.
Task pages make URLs in details clickable (`urlize`). After a gap (Watson offline > 1 h since the last pass) the missed hours also list mail already archived
without a user label (`{in:inbox has:nouserlabels}`, paged up to 500), so mail I read and archived meanwhile
is still triaged. Automated delivery / monitoring alerts (SES bounces, suppression notices, uptime alerts) are not tasks unless a
person writes about the problem. New mail on a thread whose task I deleted is ignored (no AI call). Meeting-notes emails (Gemini's, or a thread the meeting pipeline took as notes) are never
triaged here: the meeting pipeline makes one task per action item, each in its own project. Tasks are the account owner's. Read-only: nothing is sent or changed in Gmail. Gmail's per-user quota (6,000 units / min in the email-eddie project, lowered from 15,000 by Google) is shared by every app of the email-eddie Cloud project (EmailEddie too): a quota 403 / 429 raises `SourceBusy`, the run is skipped and retried next pass, and only becomes a source error after 2 h without a good sync (`sync.BUSY_GRACE`).

### Google Sheets (`sources/gsheet.py`)

A project's task sheet (e.g. a client tracker) is linked like a repo: project page →
Repos & sheets, paste the sheet URL (`api_link_repo` sends sheet URLs to
`gsheet.link`). Source kind `gsheet`, locator `docs.google.com/spreadsheets/d/<id>`,
read with the first connected Google account that can open it (`config.account`),
via Drive (file `version` as the cheap check, first tab exported as CSV; the Sheets
API isn't enabled in the Cloud project and isn't needed). An Excel file stored in Drive (.xlsx, same
link shape) works too: downloaded and read with the stdlib (`gsheet.xlsx_rows`), from
`config.tab` (set at link time: the named tab, else the tab the workbook opens on); date-formatted
cells become YYYY-MM-DD. Title / note rows above the table are skipped (`_header_at`). The AI maps columns once
per header (`config.columns`: title, details, id, status, assignee, priority,
end_date) and every status value (re-asked for new values); rows are then parsed
without AI. A lettered row ID (`SF512A`, `SF247-A`) whose base ID is also a row
becomes that row's subtask when created (`SourceItem.parent_ref`; a person's later change
stands). Every row is a task (ref `row <id>` or `row <title fingerprint>`, title
prefixed with the row ID); finished rows come in Done with the row's end date
(`SourceItem.done_date` / `update_task(completed_on=)`), so auto-archive files the
history. Due dates come from the sheet's due columns (`config.columns.due`, the first filled one wins,
e.g. agreed before proposed; sheets mapped earlier are asked once); end dates are never due dates. reconcile: done items are matched exactly
only (no AI); open ones go to the AI in batches of 60 against the project's other
open tasks (cross-source dedup). Rows gone from the sheet -> removed_from_source review.
Unlink (project page → Repos & sheets → Unlink, `projects.unlink_source`): the source
is disabled (hidden, no syncs); its tasks that another enabled source also lists move
to that source, the rest are deleted (tombstoned). Linking it again re-enables it.

### Docs (`core/docs.py`, `sources/gitdocs.py`, migration 021)

Pages per project, a very basic Notion. Two kinds, one `docs` table:
- **From a repo** (`source_id` + `path`): the repo's `docs/` folder in the
  `watson-docs` skill format (`dev-docs/` when the repo has `dev-docs/README.md`),
  its root README.md (front page) and files the index lists under `include`.
  Switched on per repo (`sources.config.docs`: project page → Repos & sheets →
  Docs on/off, or `watson source docs <id> on|off`; piloted one repo at a time).
  `gitdocs.sync` runs inside the git source's check() after the fetch, default
  branch only, no AI: a hash of the files' blob ids (`state.docs_hash`) is the
  cheap check, then only changed blobs are read. Frontmatter -> title, type,
  summary, tags, status, updated (invalid YAML, e.g. an unquoted colon in a summary,
  falls back to line-by-line `key: value`); the leading `# title` is dropped from
  the body. Files gone from the repo leave Watson. Read-only in Watson.
- **Written in Watson** (`source_id` NULL): created and edited by people (board,
  MCP add_doc / update_doc), nestable (`parent_id`, any depth, same project),
  versions in `doc_versions` (saves by one person within 10 min are one version;
  restore), tombstone delete with subpages (`deleted_at`, Undo toast). A page in a
  private Inbox project is private.
- Visibility = the project's (`users.project_visible`). Search: FTS5 `docs_fts`
  (title > summary / tags > body, prefix matching, outdated / superseded last).
  Activity entity `doc`.
- Board (`web/docs_routes.py`, `doc.html`, `docs.html`, `_docs.html`), Notion-like:
  `/docs` follows the header project picker (the one filter; `/docs?project=<slug>`,
  old `/docs/p/<slug>` redirects): recently edited cards, then each project's pages
  and repo docs; New page goes where the picker points (project, company's general
  project, else private). Sidebar: Search (quick search dialog, ⌘K anywhere,
  `/api/docs/search`, scope or all projects) and a fold per project in scope with
  its page tree (carets for subpages, + on hover adds a page inside; repo docs in
  their own fold with folders). `/docs/<id>`: breadcrumb bar, "Edited …", ··· menu
  (add a page inside, summary / tags / status / move, versions, delete); repo pages
  show "Edit on GitHub". Pages written in Watson are edited in place: the title is
  always editable; clicking the text (or E) swaps the rendered Markdown for its
  source with a formatting toolbar, Esc / clicking away renders it again; autosave
  (`[data-doc-page]` in app.js). Markdown: `web/markdown.py` (markdown-it-py; raw
  HTML shown as text; relative links between a repo's pages open in Watson, images
  come from the mirror via `/docs/<id>/file`).
- MCP: search_docs, list_docs, get_doc, add_doc, update_doc.

### Assignee and Mine / All (migration 016)

`tasks.assignee` (user-owned field; sources set it via `SourceItem.assignee`, None =
source doesn't say). "Mine" = unassigned or the assignee names me by first name
(`tasks.mine_condition`, "Awadesh/Sushma" counts). Board header switch Mine | All
(`?who=`, cookie `watson_who`, default mine) on Today, Board, List and project pages;
cards show `@assignee`; the task page's "Assigned to" is a multi-pick of individual names (people, the company team, names used in the project, "+ Someone else"); stored joined with "/" (`tasks.split_assignees` normalizes "Sushma/ Bhaskar", "A, B"); none = mine. MCP get_open_work / plan_day are mine only; search_tasks(who=).

### WhatsApp (`sources/whatsapp.py`, migration 014)

WhatsApp Desktop (Mac App Store) on the Mac Mini, linked to my WhatsApp Business
number. Its database (`~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/ChatStorage.sqlite`)
is guarded by macOS, so a one-purpose helper, **Watson WhatsApp Copier**
(`deploy/whatsapp-copier/main.swift`, `deploy/install-whatsapp-copier.sh`, launchd
`com.watson.whatsapp-copier`, hourly), is the only thing with Full Disk Access: when
WhatsApp's files changed it snapshots the DB (SQLite backup API) into
`data/whatsapp/ChatStorage.sqlite` (+ `status.json`). Watson reads only that copy,
read-only; nothing is written to WhatsApp or sent. The FDA grant is tied to the
ad-hoc build: the installer builds once and never rebuilds unless `--rebuild`
(then re-tick it in Full Disk Access). Don't change main.swift casually.
Chats are opt-in (Settings → WhatsApp: every chat listed with search; Read adds a
`whatsapp_chats` row from `config.default_since` 2026-11-01; per chat start date,
default project, Stop reading). One `sources` row (kind `whatsapp`, the owner's);
check() marks chats with newer messages pending when the snapshot changed;
`process_pending` sends each chat's next batch (<= 16k chars, plus 15 earlier
messages as context and the chat's open tasks) to one AI call: items with owner
me -> task (`matching.reconcile`, ref `whatsapp <jid>`), other -> skipped, unclear
-> `whatsapp_item` review (Add / Skip); `done` closes the chat's open tasks
(status forward only). Cursor `through` = WhatsApp message date (secs since 2001).
Text only; media shows as "[image: caption]" etc. The DB layout is WhatsApp's own:
if it changes, the source shows an error and nothing is guessed.

Settings (owner only) has one page per tab (`/settings/<tab>`, side list on
desktop, pill bar on phones): `people` (add/remove people + a project × member
access grid), `google` (connect / reconnect / disconnect), `whatsapp` (chats to read), `code` (gh login,
GitLab Keychain token), `claude` (MCP clients per person, revoke), `activity`
(changes + sync runs; `/activity` redirects here; badge = failing sources), `general`
(access and automation). `/settings` redirects to People (or to Google with a
connect result).

Triggers: scheduler every 10 min (`WATSON_SYNC_INTERVAL`), on demand
(`watson sync`, MCP `sync_now`), GitHub push webhook at `/hooks/github`
(enabled by `WATSON_GITHUB_WEBHOOK_SECRET` in `.env`; a push syncs only that repo).
`sources/ghhooks.py` adds the webhooks itself on a GitHub repo's first sync, with
my gh login (needs the `admin:org_hook` scope): one org webhook per org (covers
new repos too), a repo webhook for repos under a personal account; recorded in
`sources.config.webhook`, failures in `webhook_error` (retried daily). Covered
repos are polled only hourly (`WATSON_GITHUB_POLL_INTERVAL`) as a safety net;
GitLab repos and Google accounts keep the 10-minute check. Watson never deletes hooks.

Git specifics: GitHub (`owner/repo` or URL) and GitLab (full URL, nested groups
OK; self-hosted hosts via `WATSON_GITLAB_HOSTS`). Mirrors are `git clone --mirror`
in `data/repos/<owner>__<repo>.git` (GitHub) or `<host>__<group>__<repo>.git`,
read with `git show`. Auth: GitHub via the gh credential helper; GitLab via a
`read_repository` token in the macOS Keychain (account `watson`, service
`watson-gitlab`, or `watson-gitlab-<host>`), passed only to Watson's git
commands (`GIT_CONFIG_*` env in `sources/git.py`). Source links use `/blob/`
(GitHub) or `/-/blob/` (GitLab). Repos without TASKS.md:
first run AI picks the files (`task_files_status: proposed`) and opens a
`confirm_task_files` review; confirm -> stored in `sources.config.task_files`
and reused on every scan; reject -> source paused quietly (no error) until a
TASKS.md appears or `watson source files <id> <paths>`. No candidate files, or
the AI finds no tasks -> `none_found`, no review; it looks again only when the
candidate files change.

## TASKS.md standard (what the git source parses)

Every repo follows the `watson-tasks` skill format (see "Task management" below).
Watson reads TASKS.md plus every file under `task_files`; files never contain
task IDs. Parsed metadata: `priority`, `due`, `tags` (comma-separated),
`blocked-by` / `reason`, `effort`; other keys (`owner`, `client`, `done`) are kept in the raw snapshot.
Optional `url:` (or `website:`) in TASKS.md frontmatter sets the project's
website when I haven't set one.

## Build status

Tracked in [TASKS.md](TASKS.md).

## Task management

The task format for every repo lives in one place: the `watson-tasks` skill,
`skills/watson-tasks/SKILL.md` in this repo. `deploy/install-skills.sh`
symlinks it into `~/.claude/skills/` and adds a pointer to `~/.claude/CLAUDE.md`,
so every Claude Code session on this Mac uses it; edit the skill here and every
project follows. Keep it in step with `sources/tasksmd.py` (the parser).

This repo: project **Watson**, key `WA`, area files `tasks/mcp.md`,
`tasks/sources.md`, `tasks/ops.md`. Use the skill whenever work is planned,
started, finished, blocked or dropped.

## Operations

- launchd agents run `Watson.app/Contents/MacOS/Watson service|tunnel` with
  `AssociatedBundleIdentifiers = com.watson`, so App Background Activity
  shows "Watson". Re-run `deploy/install-service.sh` after changing it.
- Restart after code changes: `launchctl kickstart -k gui/$(id -u)/com.watson.service`.
- Logs: `data/logs/watson.log`, `data/logs/service.*.log`, `data/logs/cloudflared.*.log`.

## Public access (Cloudflare)

- Tunnel `watson` (id ee2b1ed8-a595-4107-be7b-46090463f5c7, account SimplifyS
  Digital, zone awade.sh). Config, credentials and origin cert live in
  `data/cloudflared/` (gitignored). Both hostnames go to `127.0.0.1:8766`;
  `watson/web/auth.py` routes by Host.
- `watson.awade.sh` (board): Cloudflare Access app `watson`, team
  `simplifys.cloudflareaccess.com`, reusable policy "Watson users"
  (awadesh@simplifys.com, sanchit@neo42.co). A new person goes in both the
  policy and Settings → People; they get the board and can connect their own
  Claude (MCP consent page). Removing someone in Settings also revokes their
  Claude connections. Session 1 week. Login: one-time PIN only (app Login methods: One-time PIN, instant
  authentication, so no provider chooser) (Google IdP can be added later
  without app changes). The app re-verifies the `Cf-Access-Jwt-Assertion` JWT
  (signature via team JWKS, `aud`, `iss`, owner or board-user email); config in `.env`:
  `WATSON_ACCESS_TEAM_DOMAIN`, `WATSON_ACCESS_AUD`, `WATSON_OWNER_EMAIL` (+ optional `WATSON_OWNER_NAME`, `WATSON_BOARD_USERS` seed).
  Missing config = nobody gets in.
- `watson-mcp.awade.sh` (MCP): not behind Access; only `/mcp`, `/.well-known/`,
  `/oauth/`, `/hooks/` are served, everything else 404.
- Requests carrying Cloudflare headers (`Cf-Ray`, `Cf-Connecting-IP`) are never
  treated as local, whatever their Host.

## MCP server (claude.ai connector)

`https://watson-mcp.awade.sh/mcp`, streamable HTTP (stateless, JSON responses),
served by the Watson service. Tools: get_open_work, list_projects,
get_project, list_companies, get_task, search_tasks, review_queue, plan_day, add_task,
search_docs, list_docs, get_doc, add_doc, update_doc,
update_task (incl. parent: file as a subtask), onboard_project, set_project_priority, approve_archive,
resolve_review, sync_now, add_meeting_notes, new_meeting_ids, list_meetings,
get_meeting. The claude.ai side (Project instructions, 8:00 overview, Claude
Meetings routine) is in `docs/claude-ai.md`: edit there, paste into claude.ai. All act as me('mcp') through watson.core.

Auth (OAuth 2.1, `watson/core/oauth.py`):
- Discovery: `/.well-known/oauth-protected-resource` and
  `/.well-known/oauth-authorization-server` on the MCP host; issuer is the MCP host.
- Dynamic client registration at `/oauth/register`; redirect URIs limited to
  https://claude.ai, https://claude.com and http://localhost / 127.0.0.1.
- The consent page `/oauth/authorize` is served only on the board host, so
  Cloudflare Access + the JWT check decide who can approve (only me).
- Authorization code + PKCE S256, public clients. Access tokens 1 h, refresh
  tokens 30 days, rotated; a reused refresh token or replayed code revokes the
  grant. Only SHA-256 hashes are stored (`oauth_clients/codes/tokens`).
- `/mcp` on the MCP host needs `Authorization: Bearer`; otherwise 401 with
  `WWW-Authenticate: Bearer resource_metadata=...`. Localhost needs no token.

## Board

Layout: on desktop (lg+) a left sidebar (Notion-like) holds Search (⌘K), the navigation, the
docs page tree on docs pages (`{% block sidebar %}`, scrolls on its own) and Settings;
the top bar keeps the project picker, Mine / All and Sync. Below lg the top bar has
the navigation (md) and phones the bottom tab bar (Today, Inbox, Tasks, Docs,
Projects, Meetings).

Views: Today (overdue / due or planned today / in progress / this week /
blocked), Inbox (everything waiting for me, in two parts: **To decide** = the review queue
(no separate Review page; `/review` redirects here), each item with its project (task's, else the
AI's pick `payload.project_id`, else its source's: `reviews._PROJECT_SQL`), filtered by the header
project with per-project pills, and its actions in the row (Add as mine / Skip, Merge / Keep both,
Mark done / Keep open / Archive, Confirm / Reject); meeting / WhatsApp items have a project select
(`reviews.set_project`, where Add as mine puts them); tick + "Decide selected…" (accept / decline =
each kind's yes / no) or "Move selected to…"; a bin on each row and "Delete selected" delete false tasks
(tombstone) or discard meeting / WhatsApp items (= Skip); and **Unsorted tasks** = my private Inbox project
(per-row "Move to…" moves at once). "Suggest projects" = one AI call via `core/inbox.py` for both
(review items as `R<id>`), suggestions only move on click. Nav badge = both, red while decisions wait), Tasks (one page, `tasks.html` / `routes._tasks_view`, with a
Board | List switch: `/board` Kanban (drag; long-press on touch; status menu and delete on touch
cards, delete on hover elsewhere) and `/list` (sortable columns); both share the filters (search,
status, priority, origin = the task's source: GitHub / GitLab (one option) / Google Sheets / WhatsApp /
Meetings / Email / Added by hand, only those with tasks, `routes.origin`; tag pills, header project, Mine / All), the switch keeps them (`qs`
helper), and the nav's `/tasks` opens the view used last (cookie `watson_view`)), Projects (cards) and project page
(edit, link repos), Task detail (edit; fields I own are labelled "yours";
source links; history), Activity (Settings → Activity & logs: changes + sync runs).
Source errors show as a banner on every page. Settings tabs share
`settings_base.html` (blocks `settings`, `settings_actions`, `settings_width`).

Secondary info (repos, website, context on cards; Edit / Repos / History on
the project page; Source / History on the task page) sits in collapsed
`<details class="fold">` sections (`fold` macro). Task rows and board cards
don't show the source link; the task page does. Priority is shown as a coloured
left edge (`data-pri` + `pri_attr` macro: red urgent, orange high, indigo
medium, grey low), with a legend on Board and List; overdue is the chip only. Done/archived tasks
never show due/overdue chips, only "Done <date>" (app.js hides them on drag to Done). Pages are up to 1600px wide;
the Board uses the full window (`{% block width %}`); its columns stay in one row (min 17rem each, sharing the width) and scroll sideways when they don't fit.

Header project picker (all pages): scopes Today, Board and List to one project;
`?project=<slug>` sets it and a cookie (`watson_project`) remembers it; on other
pages picking a project opens the Board. `routes._scope()`.
With a project picked, the header Sync button syncs only that project's repos
(`sync.sync_project`, also MCP `sync_now(project)`); with none, everything.

Edit forms send only the fields that changed, so only those become mine.
History shows who made each change (`who` macro: "You" or the person's first name).
Server-rendered Jinja + Tailwind CSS v4, no external JS/CSS at runtime. Styles:
edit templates (Tailwind utilities) or `watson/web/tailwind.css`, then run
`deploy/build-css.sh` (Tailwind standalone CLI, `brew install tailwindcss`,
no Node) and commit the rebuilt `static/app.css`. Bump `?v=` in base.html when
changing static files. Hooks used by app.js: `.kanban .col .col-body .kcard
.count .toast`, `form[data-edit]`, `form[data-create]`, `[data-post]`.

## Working on Watson

- venv: `.venv` (Python 3.13). `pip install -e ".[dev]"`, then `.venv/bin/watson`.
- Tests: `.venv/bin/pytest -q`. Core tests use a temp DB; keep ownership-rule
  tests passing.
- Secrets live in `.env` (gitignored) or macOS Keychain. Never commit them.
- Timezone: dates I see (due, planned, "today") are IST; stored timestamps are UTC.
