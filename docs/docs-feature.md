---
title: Docs in Watson
type: overview
summary: "Watson's basic Notion: pages read from a repo's docs/ folder and pages written in Watson, how repo docs sync, editing, versions, search and the MCP tools."
tags: docs
status: current
updated: 2026-12-26
---

# Docs in Watson

Code: `watson/core/docs.py`, `watson/sources/gitdocs.py`,
`watson/web/docs_routes.py`, `watson/web/markdown.py` (migration 021). Pages
per project, a very basic Notion. Two kinds share one `docs` table.

## From a repo

Rows with `source_id` + `path`.

- What is read: the repo's `docs/` folder in the `watson-docs` skill format
  (`skills/watson-docs/SKILL.md`; `dev-docs/` when the repo has
  `dev-docs/README.md`), its root README.md (the front page) and the files the
  index lists under `include`.
- Switched on per repo: `sources.config.docs`, project page → Repos & sheets →
  Docs on/off, or `watson source docs <id> on|off`. Rolled out one repo at a time.
- `gitdocs.sync` runs inside the git source's check() after the fetch, default
  branch only ([decision](decisions/2026-12-26-docs-from-the-default-branch-only.md)),
  no AI. A hash of the files' blob ids (`state.docs_hash`) is the cheap check;
  then only changed blobs are read.
- Frontmatter → title, type, summary, tags, status, updated. Invalid YAML (e.g.
  an unquoted colon in a summary) falls back to line-by-line `key: value`. The
  leading `# title` is dropped from the body. Unknown types become `notes`.
- Files gone from the repo leave Watson. Read-only in Watson: the page links to
  the file on GitHub / GitLab to change it there.

## Written in Watson

Rows with `source_id` NULL.

- Created and edited by people (board, MCP add_doc / update_doc).
- Nestable (`parent_id`, any depth, same project); moving a page to another
  project moves its subpages.
- Versions in `doc_versions`: saves by one person within 10 minutes are one
  version (`VERSION_GAP`); any version can be restored.
- Delete is a tombstone with subpages (`deleted_at`, Undo toast).
- A page in a private Inbox project is private.

## Visibility and search

- Visibility = the project's (`users.project_visible`): anyone who sees a
  project's tasks sees its docs ([people-and-access.md](people-and-access.md)).
- Search: FTS5 table `docs_fts` (bm25 weights title 10 > summary 5 > tags 3 >
  body 1, prefix matching; outdated / superseded pages last).
- Activity entity `doc`: one log entry per editing session.

## On the board

Notion-like ([board.md](board.md)):

- `/docs` follows the header project picker, the one filter
  (`/docs?project=<slug>`; the old `/docs/p/<slug>` redirects): recently edited
  cards, then each project's pages and repo docs. New page goes where the
  picker points (the project, a company's general project, else private pages).
- Sidebar: Search (quick search dialog, ⌘K anywhere, `/api/docs/search`, in
  scope or all projects) and a fold per project in scope with its page tree
  (carets for subpages, + on hover adds a page inside; repo docs in their own
  fold with folders).
- `/docs/<id>`: breadcrumb bar, "Edited …", ··· menu (add a page inside,
  summary / tags / status / move, versions, delete); repo pages show "Edit on
  GitHub".
- Pages written in Watson are edited in place: the title is always editable;
  clicking the text (or E) swaps the rendered Markdown for its source with a
  formatting toolbar; Esc or clicking away renders it again; autosave
  (`[data-doc-page]` in `app.js`).
- Markdown (`web/markdown.py`, markdown-it-py): raw HTML is shown as text;
  relative links between a repo's pages open in Watson; images come from the
  mirror via `/docs/<id>/file`.

## MCP

search_docs, list_docs, get_doc, add_doc, update_doc ([mcp-server.md](mcp-server.md)).
