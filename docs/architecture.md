---
title: Architecture
type: overview
summary: "How Watson fits together: sources, the AI layer, the core and its SQLite store, and the board and MCP interfaces, with a map of the code."
tags: architecture
status: current
updated: 2026-12-26
---

# Architecture

Watson is Awadesh's work assistant, shared with a few people (Sanchit). It runs
on the Mac Mini at `~/KrankyKoder/watson`, collects tasks from sources (GitHub
and GitLab repos, Google Sheets, meeting notes, email, WhatsApp, plus tasks
added by hand), keeps them in one SQLite database, and serves them through a
board web app and a remote MCP server used from claude.ai. It also holds docs:
pages read from repos and pages written in Watson ([docs-feature.md](docs-feature.md)).

The name "watson" is used everywhere: folder, `data/watson.db`, launchd labels
(`com.watson.service`, `com.watson.cloudflared`), service names.

## The parts

```
 sources (adapters)        AI layer                core                  interfaces
 ┌──────────────┐   ┌────────────────────┐   ┌──────────────────┐   ┌───────────────────────┐
 │ git          │──▶│ claude -p --output │──▶│ projects / tasks │◀──│ board (FastAPI+HTML)  │
 │ gsheet       │   │ -format json       │   │ ownership rules  │   │ watson.awade.sh       │
 │ google, mail │   │ interpret + dedup  │   │ reviews/activity │◀──│ MCP server (HTTP)     │
 │ whatsapp ... │   └────────────────────┘   └────────┬─────────┘   │ watson-mcp.awade.sh   │
 └──────────────┘                                     │             └───────────────────────┘
                                               data/watson.db             ▲ Cloudflare Tunnel
```

1. **Data store**: `data/watson.db` (SQLite, WAL), the single master copy.
   The schema is in `watson/migrations/NNN_*.sql`, applied in order on connect
   via `PRAGMA user_version`. An applied migration is never edited; changes are
   a new file. See [data-model.md](data-model.md).
2. **Watson service**: one always-on process under launchd
   (`watson/service.py`, 127.0.0.1:8766). It runs the source scheduler, the AI
   processing, the board and the MCP server. See [operations.md](operations.md).
3. **AI layer**: Claude Code headless (`claude -p ... --output-format json`,
   `watson/ai.py`: `ask_json(prompt, schema)`, no tools). Used to interpret
   sources that don't follow the TASKS.md standard, to match tasks across scans
   and sources when wording changes, and to read free text (meetings, email,
   WhatsApp). Never used when a cheap check says nothing changed.
   - Auth: `CLAUDE_CODE_OAUTH_TOKEN` in `.env` (from `claude setup-token`, valid
     about a year, on the Claude subscription) and `WATSON_CLAUDE_TOKEN_DATE`
     (when it was made). Never `ANTHROPIC_API_KEY`; see
     [the decision](decisions/2026-12-02-ai-on-the-claude-subscription.md).
   - Settings → General shows the token's status and the renewal steps. From
     30 days before expiry a banner (owner) and get_open_work's
     `source_errors` give a reminder (`core/agenda.claude_token`).
4. **Interfaces**: the board web app ([board.md](board.md)) and the remote MCP
   connector ([mcp-server.md](mcp-server.md)), both published through one
   Cloudflare Tunnel ([public-access.md](public-access.md)). Tailscale is admin
   access only; Watson never depends on it.

Every interface reads and writes through `watson.core`, so ownership rules,
dedup and the activity log always apply ([task-ownership.md](task-ownership.md)).

## Where things live

```
watson/
  config.py        paths (data/, repos/, logs/), timezone (Asia/Kolkata), .env loading
  db.py            connect(), migrate(), transaction(), now() (UTC), today() (IST)
  model.py         statuses, project types, priorities, Actor, ownership field sets
  core/            ALL reads/writes of watson.db go through here
    projects.py    projects + sources (linked repos and sheets)
    tasks.py       tasks + ownership rules (watson_may_set)
    reviews.py     review queue, shown in the Inbox
    activity.py    activity log (actor me|watson, via board|mcp|cli|git|...)
    runs.py        run log for every sync / AI run
    oauth.py       OAuth 2.1 server for the MCP connector (hashes only)
    users.py       people (owner + members), the current user (contextvar), visibility
    companies.py   companies above projects
    agenda.py      Today / This week buckets, source health (board + MCP)
    docs.py        docs: pages per project (repo docs/ folders + pages written in Watson), search
    inbox.py       "Suggest projects" for Inbox items
  sources/         pluggable source adapters (see docs/sources/)
    base.py        SourceAdapter contract (check -> extract), SourceItem, Snapshot
    registry.py    kind -> adapter; new adapters are registered here
    git.py         GitHub / GitLab repos: bare mirrors, fetch + blob-hash check, TASKS.md or AI
    tasksmd.py     TASKS.md parser
    gitdocs.py     a repo's docs/ folder -> docs
    matching.py    reconcile items <-> tasks: fingerprint, then AI; removed -> review
    sync.py        sync_source / sync_all / sync_locator (webhook); run log, locks
    ghhooks.py     GitHub push webhooks
    projectmeta.py project website and logo
    meetings.py, google.py, calendar.py, emailtasks.py, gsheet.py, whatsapp.py
  web/             board web app (served by service.py)
    routes.py      pages (Jinja) + /api JSON writes (need the X-Watson: 1 header)
    docs_routes.py docs pages and API
    markdown.py    Markdown rendering for docs
    oauth.py       OAuth endpoints: metadata, register, authorize (consent), token
    auth.py        host/access guard: localhost, board (Access JWT), MCP host (MCP paths only)
    templates/     base.html, _macros.html, one template per view
    tailwind.css   Tailwind v4 source (components: .surface .btn .input .chip ...)
    static/        app.css (built from tailwind.css, committed), app.js (vanilla)
  ai.py            claude -p wrapper
  mcp_server.py    remote MCP server (MCP SDK 2.x MCPServer): tools -> watson.core as me('mcp')
  service.py       always-on process: scheduler thread + FastAPI app (127.0.0.1:8766)
  logs.py          data/logs/watson.log
  migrations/      NNN_name.sql
  cli.py           `watson` admin CLI (acts as me, via 'cli')
deploy/            launchd installers (install-service.sh, install-whatsapp-copier.sh),
                   install-skills.sh, build-css.sh, whatsapp-copier/
skills/            Claude Code skills shared by all repos (watson-tasks, watson-docs)
Watson.app/        generated by deploy/install-service.sh (gitignored)
tests/             pytest
data/              gitignored: watson.db, repos/ (mirrors), logs/, icons/, cloudflared/, whatsapp/
```

## Failures

Every run is logged in `runs`. On failure Watson keeps the last good data, sets
`sources.last_error`, and shows it as a banner on every board page and in the
morning overview (get_open_work's `source_errors`).

## Time

Dates people see (due, planned, "today") are IST (`config.TZ`, `WATSON_TZ`);
stored timestamps are UTC (`db.now()`; `db.today()` is the IST date).
