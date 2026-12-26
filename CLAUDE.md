# Watson

Watson is Awadesh's work assistant, shared with a few people (Sanchit). It runs
on the Mac Mini at `~/KrankyKoder/watson`, collects tasks from sources (GitHub /
GitLab repos, Google Sheets, meetings, email, WhatsApp, manual tasks) into one
SQLite database (`data/watson.db`), holds project docs, and serves them through
a board web app and a remote MCP server used from claude.ai.

## Documentation
Docs live in docs/ (index: docs/README.md), in the format of the
`watson-docs` skill. Read the index at the start of work; update the docs
in the same change whenever setup, deploy, APIs, architecture or a decision
changes.

Before changing an area, read its doc:

| Working on | Read first |
|---|---|
| anything (the parts, the code map) | [docs/architecture.md](docs/architecture.md) |
| tasks, ownership, deleting, IDs | [docs/task-ownership.md](docs/task-ownership.md), [docs/data-model.md](docs/data-model.md) |
| users, companies, visibility | [docs/people-and-access.md](docs/people-and-access.md) |
| `watson/sources/*` | [docs/sources/sync.md](docs/sources/sync.md) and the source's own doc in `docs/sources/` |
| docs (`core/docs.py`, `gitdocs.py`, docs pages) | [docs/docs-feature.md](docs/docs-feature.md) |
| the board (`watson/web/`) | [docs/board.md](docs/board.md) |
| `mcp_server.py`, OAuth | [docs/mcp-server.md](docs/mcp-server.md), [docs/claude-ai.md](docs/claude-ai.md) |
| `web/auth.py`, Cloudflare | [docs/public-access.md](docs/public-access.md) |
| launchd, restarts, tokens | [docs/operations.md](docs/operations.md) |

## Rules that must hold everywhere

- **Every interface goes through `watson.core`.** No SQL in the board, MCP
  server or adapters, so ownership rules, dedup and the activity log always apply.
- **Every write carries an `Actor`**: `me(via)` for anything a person does
  (board, MCP, CLI), `watson(via)` for automated changes (via = the adapter kind).
- **Ownership**: Watson keeps `title`, `details`, `source_id`, `source_url`,
  `last_seen_at` in sync; fields in `model.USER_OWNED_FIELDS` become a person's
  once set and Watson never overrides them, except moving a status forward
  (`model.STATUS_RANK`). Watson never sets or leaves `archived` (auto-archive
  aside) and never writes `notes` or `planned_date`. Only the primary source
  changes title / details. Details: [docs/task-ownership.md](docs/task-ownership.md).
- **Watson is the source of truth**; sources are inputs. A task gone from its
  source goes to review, never silently changes.
- **Watson never deletes tasks; only a person does** (tombstone, `deleted_at`).
  Every read must hide tombstones; reconcile must keep matching them and do nothing.
- **Visibility**: every project / task / doc read uses `users.project_visible`;
  someone else's private rows (Inboxes, meetings, Google accounts) behave as if
  absent (`users.visible`). Settings is owner only.
- **Never write to repos.** Read the mirrors in `data/repos/` only; never touch
  working copies in `~/KrankyKoder/*`.
- **Task IDs** are `<project key>-<number>`; resolve them with
  `core.tasks.resolve_ref`; never show `tasks.id`.
- **AI**: only through `watson/ai.py`; never when a cheap check says nothing
  changed; all AI calls happen before the write transaction. Auth is
  `CLAUDE_CODE_OAUTH_TOKEN`; never use `ANTHROPIC_API_KEY`.
- **Failures**: log the run in `runs`, keep the last good data, set
  `sources.last_error`.
- **Migrations**: `watson/migrations/NNN_*.sql`, applied by `PRAGMA
  user_version`. Never edit an applied migration; add a new file.
- **New source** = a `SourceAdapter` in `watson/sources/` registered in
  `registry.py`; the core doesn't change.
- **WhatsApp copier**: don't change `deploy/whatsapp-copier/main.swift`
  casually; a rebuild loses its Full Disk Access grant.
- **Secrets** live in `.env` (gitignored) or the macOS Keychain. Never commit
  them or write them in docs.
- **Time**: dates people see are IST (`db.today()`); stored timestamps are UTC (`db.now()`).

## Working on Watson

- venv: `.venv` (Python 3.13). `pip install -e ".[dev]"`, then `.venv/bin/watson`.
- Tests: `.venv/bin/pytest -q`. Core tests use a temp DB; keep the
  ownership-rule tests passing.
- Restart after code changes: `launchctl kickstart -k gui/$(id -u)/com.watson.service`.
- Try changes against real data on a copy, never the live DB: see "A test
  copy" in [docs/operations.md](docs/operations.md).
- Board styles: edit templates (Tailwind utilities) or `watson/web/tailwind.css`,
  run `zsh deploy/build-css.sh`, commit the rebuilt `static/app.css`. Bump `?v=`
  in `base.html` when changing static files. No external JS or CSS at runtime.
- Board edit forms send only the fields that changed. `/api` writes need the
  `X-Watson: 1` header.
- Keep `skills/watson-tasks/SKILL.md` in step with `sources/tasksmd.py`, and
  `skills/watson-docs/SKILL.md` in step with `sources/gitdocs.py`.
- The claude.ai texts (Project instructions, morning overview, Claude Meetings
  routine) live in `docs/claude-ai.md`: edit there, then Awadesh pastes them
  into claude.ai. Update them when MCP tools change.
- Update `docs/mcp-server.md` when MCP tools change, and the source's doc in
  `docs/sources/` when a source's behaviour changes.

## Task management

The task format for every repo lives in one place: the `watson-tasks` skill,
`skills/watson-tasks/SKILL.md` in this repo (`watson-docs` likewise for docs).
`deploy/install-skills.sh` symlinks them into `~/.claude/skills/` and adds
pointers to `~/.claude/CLAUDE.md`, so every Claude Code session on this Mac
uses them; edit the skills here and every project follows.

This repo: project **Watson**, key `WA`, area files `tasks/mcp.md`,
`tasks/sources.md`, `tasks/ops.md`. Use the skill whenever work is planned,
started, finished, blocked or dropped. Build status is tracked in
[TASKS.md](TASKS.md).
