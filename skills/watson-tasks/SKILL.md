---
name: watson-tasks
description: Keep a repo's TASKS.md and tasks/*.md (work to be done: it has a status and gets finished) up to date in Awadesh's task format (read by Watson). Knowledge that stays true after the work (how things work, setup, decisions) is not a task; it belongs to watson-docs. Use at the start of work in any repo, and whenever work is planned, started, finished, blocked or dropped, when Awadesh mentions a new task, or when a repo has no TASKS.md yet or keeps its todos in another format.
---

# Repo tasks (Watson format)

Every repo keeps its tasks in TASKS.md plus the area files it lists. Watson
(Awadesh's work assistant) reads them from GitHub/GitLab, gives each task an ID,
deduplicates across sources and handles archiving. So the files must be in this
exact format, contain no IDs, and never lose tasks.

## When to act

- **Start of work**: read TASKS.md and only the task file(s) for the area you're
  working on, not all of them.
- **Planned / started / finished / blocked / dropped**: update the right file
  right away, in the same change as the work when possible.
- **Awadesh mentions a new task**: add it to the right area file.
- **No TASKS.md yet**: create one (see Setup). If the repo already tracks todos
  elsewhere (TODO.md, ROADMAP.md, a list in README), move them into this format
  and leave a one-line pointer to TASKS.md in the old place; don't drop any.

## Docs or tasks?

Two skills, two kinds of content, and they never overlap. `watson-tasks` is for
**work to be done**: it has a status and one day it's finished. `watson-docs` is
for **knowledge**: how things are and why, still true after the work is done.

Ask two questions:
- **Will this be finished one day?** Then it's a task.
- **Will someone need to know or look this up after the work is done?** Then
  it's a doc.

If the answer to both is yes, it's both: the work goes in a task and the
knowledge in a doc, each in its own place.

| Situation | Task (`watson-tasks`) | Doc (`watson-docs`) |
|---|---|---|
| A feature to build | One task per piece of work, moved through the sections | A `spec` with what it must do (if it needs one), and later an `overview` / `reference` of how it works |
| A bug | A task to fix it | Nothing, unless the cause teaches something (a `notes` doc, or a line in the relevant doc) |
| A decision made with Awadesh | Follow-up work it creates | A `decision` record (or a "Why:" line in the relevant doc) |
| Something done again and again (deploy, release, key rotation) | Never a recurring task | A `runbook` |
| A one-off checklist (this launch, this migration) | Tasks (or one task with notes) | Nothing; a `runbook` only if it will be repeated |
| A meeting or a client call | Its action items | What was learned or agreed that stays true (`notes`, `spec`, `decision`) |
| Research or an investigation | A task while it's under way | The findings (`notes`) |
| Waiting on someone | A task in Blocked (`blocked-by`) | Nothing |
| An idea for later | A task in To do or Deferred | Nothing until it's worked out; then a `spec` |

Rules that follow from this:
- **Tasks don't hold knowledge.** The indented notes under a task are short
  context for that task only (a few lines). Anything longer, or anything useful
  after the task is done, goes in a doc, and the task's note points to it
  (`- details: docs/billing.md`).
- **Docs don't hold work.** No todo lists, open checkboxes or "next steps" in
  docs. A spec may say what isn't built yet; the work itself is tasks.
- **Finishing a task can mean updating a doc.** When the work changes how
  something is set up, run, called or decided, update the doc in the same
  change, before the task moves to To deploy or Done.

## Structure

- `TASKS.md` at the repo root is the entry point: frontmatter, the list of task
  files, and any tasks that don't belong to an area.
- Area files live in `tasks/<area>.md` (e.g. `tasks/ios.md`, `tasks/backend.md`).
- Keep each file small: past ~100 lines or ~40 tasks, split it by area or
  milestone into new `tasks/` files and update `task_files` in TASKS.md.
  Small repos can keep everything in TASKS.md with no `task_files`.

TASKS.md frontmatter:

```markdown
---
project: pdfEddie
repo: pdfEddie
updated: 2026-12-01
url: https://pdfeddie.com
task_files:
  - tasks/ios.md: iPhone and iPad app
  - tasks/web.md: website and web app
---
```

`url` (optional) is the product or client website. `updated` changes whenever
any task file changes.

Every task file (and TASKS.md below the frontmatter) uses these sections, in
this order; leave out empty ones:

```markdown
## In progress
- [ ] Short task title · priority: high · due: 2026-12-05
## To deploy
- [ ] Short task title (built and merged, waiting to be deployed / released)
## To do
- [ ] Short task title · priority: medium · tags: ios, android
  - Optional notes as indented bullets (Watson keeps them as the task's details)
## Blocked
- [ ] Short task title · blocked-by: waiting on Vishal for API keys
## Deferred
- [ ] Short task title · reason: after v2 launch
## Done
- [x] Short task title · done: 2026-11-27
```

## Format rules

- One task per line: `- [ ] ` then a clear, specific title, then metadata as
  ` · key: value`.
- Allowed keys, only when they apply:
  - `priority`: urgent / high / medium / low
  - `due`: YYYY-MM-DD (a real deadline, not a guess)
  - `tags`: see below
  - `effort`: e.g. `2h`, `1d`
  - `blocked-by` (Blocked), `reason` (Deferred, or `cancelled` in Done)
  - `owner`, `client`
  - `done`: YYYY-MM-DD (Done)
- **tags**: short lower-case labels, comma-separated, for the platform or area
  (`· tags: ios, android, web`, `· tags: backend`). Before adding one, check the
  tags already used in this repo's task files and reuse them; never near-duplicates
  (`ios`, not `iOS-app` / `iphone`). Leave tags off when none fit.
- No task IDs, numbers, ticket links or references to other systems in titles.
- Indented bullets under a task are notes, not separate tasks. A piece of work
  that needs its own status gets its own line. Keep notes to a few lines of
  context; longer material or anything useful after the task is done goes in a
  doc (`watson-docs`), with a note pointing to it (`- details: docs/billing.md`).
- Status change = move the line to the right section, in the same file.
- Code finished but not yet deployed or released: move it to To deploy (not Done);
  move it to Done once it is live.
- Finished: tick the box, move to Done, add `· done: <today>`. Cancelled: move
  to Done with `· reason: cancelled`.
- Keep titles stable when editing; change them only if the meaning changes
  (Watson matches tasks by title, so rewording creates churn).

## Never

- Never delete a task or remove old Done items, and never archive anything.
  Only Awadesh removes tasks, manually.
- Never put secrets, keys or customer data in task files (repos may be public).

## Setup (repo without TASKS.md)

1. Pick areas from the repo's structure (apps, services, milestones). One file
   is fine for a small repo.
2. Write TASKS.md with the frontmatter above (`project` = the product or client
   name as Awadesh uses it) and the area files.
3. Bring over existing todos (see "When to act") and anything you know is
   in progress.
4. Add this to the repo's CLAUDE.md (create it if missing) so every session
   picks the format up:

   ```markdown
   ## Task management
   Tasks live in TASKS.md and the files it lists, in the format of the
   `watson-tasks` skill. Use that skill whenever work is planned, started,
   finished, blocked or dropped.
   ```
