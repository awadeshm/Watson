---
title: The board
type: overview
summary: "The board web app: layout, the header project picker and Mine / All, each view (Today, Inbox, Tasks, Projects, task page, Meetings, Docs, Settings) and how it is built."
tags: board, web
status: current
updated: 2026-12-26
---

# The board

Code: `watson/web/` (`routes.py`, `templates/`, `static/app.js`,
`tailwind.css`). Served by the Watson service at `https://watson.awade.sh`
([public-access.md](public-access.md)).

## Layout

- Desktop (lg+): a left sidebar (Notion-like) holds Search (⌘K), the
  navigation, the docs page tree on docs pages (`{% block sidebar %}`, scrolls
  on its own) and Settings. The top bar keeps the project picker, Mine / All
  and Sync.
- Below lg the top bar has the navigation (md); phones get a bottom tab bar
  (Today, Inbox, Tasks, Docs, Projects, Meetings).
- Pages are up to 1600px wide; the Board uses the full window
  (`{% block width %}`).
- Source errors show as a banner on every page; a Claude token close to expiry
  shows one for the owner.

## Header project picker

- Scopes Today, Inbox, Board, List and Docs to one project or one company
  ("All of X", `?project=@<slug>`). `?project=<slug>` sets it and a cookie
  (`watson_project`) remembers it; on other pages picking a project opens the
  Board. `routes._scope()`.
- With a project picked, the header Sync button syncs only that project's
  repos; with none, everything.

## Mine / All

Header switch on Today, Board, List and project pages (`?who=`, cookie
`watson_who`, default mine). Mine = tasks not assigned to someone else
([data-model.md](data-model.md#tasks)). Cards show `@assignee`; the task page's
"Assigned to" is a multi-pick of individual names (people, the company team,
names used in the project, "+ Someone else"). MCP get_open_work and plan_day
are mine only; search_tasks takes `who=`.

## Views

- **Today**: overdue / due or planned today / in progress / this week /
  blocked, plus meetings missing notes.
- **Inbox**: everything waiting for me, in two parts.
  - **To decide** = the review queue (`/review` redirects here). Each item
    shows its project (the task's, else the AI's pick `payload.project_id`, else
    its source's: `reviews._PROJECT_SQL`), filtered by the header project with
    per-project pills, and its actions in the row (Add as mine / Skip, Merge /
    Keep both, Mark done / Keep open / Archive, Confirm / Reject). Meeting /
    WhatsApp items have a project select (`reviews.set_project`, where Add as
    mine puts them). Tick + "Decide selected…" (accept / decline = each kind's
    yes / no) or "Move selected to…". A bin on each row and "Delete selected"
    delete false tasks (tombstone) or discard meeting / WhatsApp items (= Skip).
  - **Unsorted tasks** = my private Inbox project (per-row "Move to…" moves at once).
  - "Suggest projects" = one AI call via `core/inbox.py` for both (review items
    as `R<id>`); suggestions only move on click.
  - Nav badge = both, red while decisions wait.
- **Tasks** (one page, `tasks.html` / `routes._tasks_view`) with a Board | List switch:
  - `/board`: Kanban (drag; long-press on touch; status menu and delete on
    touch cards, delete on hover elsewhere). Columns stay in one row (min 17rem
    each, sharing the width) and scroll sideways when they don't fit.
  - `/list`: sortable columns.
  - Shared filters: search, status, priority, origin (the task's source:
    GitHub / GitLab (one option) / Google Sheets / WhatsApp / Meetings / Email
    / Added by hand, only those with tasks, `routes.origin`), tag pills, header
    project, Mine / All. The switch keeps them (`qs` helper); `/tasks` opens
    the view used last (cookie `watson_view`).
  - Tag pills (`/board?tag=`) count only open tasks the other filters leave;
    closed ones only on a closed view. Chips `#tag` link to the filter.
  - Subtasks: the done/total chip (or "+ Subtask" on hover) opens an inline
    panel to tick and add subtasks (`subs_toggle` / `subs_panel` macros,
    `[data-subs-host]` in app.js). Board and List show top-level tasks (List
    also shows a subtask whose parent isn't listed).
- **Projects**: cards grouped by company; project page (edit, link repos and
  sheets, Docs on/off per repo, people).
- **Task page**: edit (fields a person owns are labelled "yours"), tags input
  with one-click suggestions from the project's tags, subtasks, source links,
  history, Logged date.
- **Meetings**: list and detail with minutes ([sources/meetings.md](sources/meetings.md)).
- **Docs**: [docs-feature.md](docs-feature.md).
- **Settings** (owner only), one page per tab (`/settings/<tab>`, side list on
  desktop, pill bar on phones; `settings_base.html` with blocks `settings`,
  `settings_actions`, `settings_width`): `people` (people + a project × member
  access grid), `companies`, `google`, `whatsapp`, `code` (gh login, GitLab
  Keychain token), `claude` (MCP clients per person, revoke), `activity`
  (changes + sync runs; `/activity` redirects here; badge = failing sources),
  `general` (access, automation, Claude token). `/settings` redirects to People
  (or to Google with a connect result).

## Conventions

- Secondary info (repos, website, context on cards; Edit / Repos / History on
  the project page; Source / History on the task page) sits in collapsed
  `<details class="fold">` sections (`fold` macro). Task rows and board cards
  don't show the source link; the task page does.
- Priority is a coloured left edge (`data-pri` + `pri_attr` macro: red urgent,
  orange high, indigo medium, grey low), with a legend on Board and List;
  overdue is the chip only.
- Done / archived tasks never show due or overdue chips, only "Done <date>"
  (app.js hides them on drag to Done).
- Every board delete shows an Undo toast for 8 s.

## How it's built

- Server-rendered Jinja + Tailwind CSS v4, no external JS or CSS at runtime.
- Styles: Tailwind utilities in templates or `watson/web/tailwind.css`, built
  by `deploy/build-css.sh` (Tailwind standalone CLI, `brew install
  tailwindcss`, no Node) into the committed `static/app.css`. `?v=` in
  `base.html` busts the cache when static files change.
- JSON writes go to `/api/...` and need the `X-Watson: 1` header (CSRF guard).
- Hooks used by app.js: `.kanban .col .col-body .kcard .count .toast`,
  `form[data-edit]`, `form[data-create]`, `[data-post]`, `[data-doc-page]`,
  `[data-quick-search]`.
