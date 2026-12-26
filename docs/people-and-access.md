---
title: People, companies and access
type: reference
summary: "Who can see what in Watson: the owner and members, project and company access, private Inboxes, and which rows are private to one person."
tags: access, people
status: current
updated: 2026-12-26
---

# People, companies and access

Code: `watson/core/users.py`, `watson/core/companies.py` (migrations 008, 009,
019). How people sign in is in [public-access.md](public-access.md).

## People

- The **owner** is `WATSON_OWNER_EMAIL` (name `WATSON_OWNER_NAME`), set in `.env`.
- **Members** are added in Settings → People (or seeded from
  `WATSON_BOARD_USERS` at startup). A new person goes in both the Cloudflare
  Access policy and Settings → People; removing someone in Settings also
  revokes their Claude connections.
- `web/auth.py` sets the current user per request: the Access JWT on the
  board, the OAuth grant's email on `/mcp`. No current user = the system, which
  sees everything (CLI, scheduler).
- Owner only: Settings (Google accounts, code hosts, connectors, People,
  project access).

## Project access

- `project_members` (migration 009): the owner sees every shared project; a
  member sees only projects enabled for them (Settings → People, or a project's
  People fold; `users.set_project_access`). New projects start hidden from
  members.
- `users.project_visible(alias)` is the SQL condition every project, task and
  doc read uses. Docs follow their project: anyone who sees a project's tasks
  sees its docs.

## Companies

Migration 019, `core/companies.py`. A level above projects (Kreg, 8apps,
SimplifyS).

- `projects.company_id`. `company_members` see every project of the company
  (`project_visible` checks it next to `project_members`).
- `companies.team` = names tasks may be assigned to who have no board access.
- Each company has a **general project** (`<name> (general)`, key = company
  key, `general_project_id`) for company-level work: sales conversations, admin.
- Settings → Companies: create, members, team, add or remove projects.
  Settings → People's access grid is grouped by company, with an "All of
  <company>" switch per member (company membership: every project ticked,
  including future ones). A project's Edit form has a Company select.
- Header picker: companies as groups with "All of X" (`?project=@<slug>`;
  the scope's `id` is then a list of project ids; `list_tasks` / `tags_in_use`
  take a list). The Projects page is grouped by company.
- A Google account's company (`config.default_company`, Settings → Google)
  receives the emails no project fits (its general project, else Inbox).
- AI project prompts show each project's company.
- MCP: list_companies; list_projects shows the company; get_open_work and
  search_tasks take a company.

## Private rows

- Each person has a **private Inbox** (`projects.owner`, `is_inbox`; owner:
  "Inbox" `IN`, members: "Inbox (Name)" `IN<initial>`). "Inbox" / "IN"
  resolves to the acting person's own. Docs pages in an Inbox project are private.
- Meeting notes and meetings are private to whoever brought them in
  (`meeting_notes.user`, `meetings.owner`); Google accounts are their
  connector's (`sources.owner`); `meeting_item` reviews have `reviews.user`.
- Reads go through `users.visible(...)` in core (`get_project`,
  `list_projects`, `get_task`, `list_tasks`, reviews, meetings, activity,
  calendar missing notes): someone else's private rows behave as if absent.
- "Mine" fields (`user_fields`) mean set by a person, any person.
