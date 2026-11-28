# Watson

Watson is Awadesh's personal work assistant. It runs on the Mac Mini at
`~/KrankyKoder/watson`, collects tasks from sources (v1: GitHub repos, plus
manual tasks), keeps them in one SQLite database, and serves them through a
board web app and a remote MCP server used from claude.ai.

The name "watson" is used everywhere: folder, `data/watson.db`, launchd labels
(`com.krankykoder.watson.*`), service names.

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
    reviews.py     Needs review queue (archive/keep, confirm task files, duplicates)
    activity.py    activity log (actor me|watson, via board|mcp|cli|git|...)
    runs.py        run log for every sync / AI run
  sources/         pluggable source adapters (one module per kind)
  migrations/      NNN_name.sql
  cli.py           `watson` admin CLI (acts as me, via 'cli')
tests/             pytest; run `.venv/bin/pytest -q`
data/              gitignored: watson.db, repos/ (mirrors), logs/
```

## Rules that must hold everywhere

- **Every interface goes through `watson.core`.** No SQL in the board, MCP
  server or adapters, so ownership rules, dedup and the activity log always apply.
- **Actors.** Every write carries an `Actor`: `me(via)` for anything I do
  (board, chat via MCP, CLI) and `watson(via)` for automated changes (via is
  the adapter kind, e.g. `git`). The activity log records both.
- **Ownership** (`core/tasks.py`):
  - Watson creates tasks and keeps `title`, `details`, `source_id`,
    `source_url` and `last_seen_at` in sync with the source.
  - `status, priority, due_date, planned_date, blocked_reason, effort_hours,
    notes, project_id` become mine once I set them (listed in
    `tasks.user_fields`). Watson never overrides them.
  - Exception: Watson may move a status I set **forward** on source evidence
    (rank: todo/deferred/blocked < in_progress < done).
  - Watson never sets or leaves `archived`, and never writes `notes` or
    `planned_date`.
  - Watson's rejected changes are dropped silently (they recur on every scan).
- **Never delete tasks.** A task missing from its source gets
  `removed_from_source = 1` and a `removed_from_source` review; only my
  approval archives it. If it reappears, the flag and the review clear.
- **Never write to repos.** Watson reads mirrors in `data/repos/` only and
  never touches working copies in `~/KrankyKoder/*`.
- **Watson IDs** are `tasks.id`, shown as `W-<id>`. Sources have no IDs;
  `task_links` maps each task to where it appears in each source.
- **Failures**: every run is logged in `runs`. On failure keep the last good
  data, set `sources.last_error`, and surface it on the board and in the
  morning overview.

## Data model (see `migrations/001_init.sql`)

- `projects`: type `client|paying|own_product|personal`, priority
  `urgent|high|medium|low`, context (deliverables, promised timelines).
- `sources`: one row per source instance: `kind` (adapter), `locator`,
  `project_id` (NULL for cross-project sources like a mailbox), `config` (JSON,
  incl. my confirmed task-file list), `state` (JSON cursor), health fields.
- `tasks`: statuses `todo|in_progress|blocked|deferred|done|archived`.
- `task_links`: ID mapping task <-> source item (ref, source title, fingerprint, raw).
- `snapshots`: raw source content, stored only when the content hash changes.
- `runs`, `activity`, `reviews`.

## Source adapters

Each source kind is a module in `watson/sources/`. Adding a source (Gmail,
Google Drive meeting notes, WhatsApp Desktop DB read-only) means adding an
adapter and registering it. The core doesn't change.

## TASKS.md standard (repos)

```markdown
---
project: PDF Eddie
task_files:
  - tasks/apple.md: iOS and Mac app
---
## In progress
- [ ] Title · priority: high · due: 2026-12-01
  - detail line
## To do
## Blocked
- [ ] Title · blocked-by: something
## Deferred
- [ ] Title · reason: something
## Done
```
Read TASKS.md plus every file under `task_files`. No IDs in the files.

## Build status

Built in this order, each step tested end to end before the next:

1. [x] Data store + core + CLI
2. [ ] Git source (mirror, 10-min fetch, hash check, TASKS.md parser, AI fallback, dedup)
3. [ ] Board web app
4. [ ] Cloudflare Tunnel + Access (watson.awade.sh) with JWT check in app
5. [ ] MCP server (watson-mcp.awade.sh/mcp, OAuth)
6. [ ] claude.ai Project "Watson" + 8:00 IST morning task

## Working on Watson

- venv: `.venv` (Python 3.13). `pip install -e ".[dev]"`, then `.venv/bin/watson`.
- Tests: `.venv/bin/pytest -q`. Core tests use a temp DB; keep ownership-rule
  tests passing.
- Secrets live in `.env` (gitignored) or macOS Keychain. Never commit them.
- Timezone: dates I see (due, planned, "today") are IST; stored timestamps are UTC.
