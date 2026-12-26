---
name: watson-docs
description: Keep a repo's documentation (knowledge: how things are set up, run, called and why, still true after the work is done) in docs/ in Awadesh's docs format (read by Watson). Work still to be done is not a doc; it belongs to watson-tasks. Use at the start of work in any repo (read the docs index), whenever a change affects something documented (setup, deploy, APIs, architecture, config), when a decision is made, when Awadesh asks to document or write something up, and when a repo has no docs/ yet or keeps its docs scattered or in another shape.
---

# Repo docs (Watson format)

Every repo keeps its documentation in `docs/`, one topic per Markdown file, each
with a small frontmatter block, plus an index at `docs/README.md`. Watson
(Awadesh's work assistant) reads these files from GitHub/GitLab (default branch
only), shows them per project next to the tasks, and makes them searchable on
its board and from claude.ai. So every repo must use the same layout and
frontmatter, and the docs must describe how things are *now*.

Docs are for people who don't have the code open: Awadesh weeks later, a
teammate (Sanchit), a client, and Claude sessions in other repos or on claude.ai.

## When to act

- **Start of work**: read `docs/README.md` (the index) and only the docs for the
  area you're working on, not all of them. Treat them as the current truth; if
  the code disagrees, the doc is out of date (fix it, see below).
- **A change affects something documented** (setup steps, deploy, env vars,
  API endpoints or payloads, architecture, data model, limits, URLs, accounts):
  update the doc **in the same change** as the code. A merged change with a
  stale doc is unfinished work.
- **Something new and non-obvious is built** that someone will need to
  understand, run or call later: write a doc for it.
- **A decision is made** with Awadesh (an approach chosen, an option rejected, a
  rule agreed): write a decision record (see "Decisions").
- **Awadesh asks** to document, write up, note down or save something for later:
  write it as a doc here (in this repo, if it belongs to this project).
- **You explain the same non-obvious thing twice** (or spent real effort working
  it out): offer to save it as a doc.
- **A doc is wrong**: fix it right away, in the change you're making if possible.
- **No `docs/` yet, or docs are scattered** (`Docs/`, root-level notes, docs
  inside code folders, CAPS names, no frontmatter): see "Setup".

Not every change needs a doc. Bug fixes, refactors and small features that
don't change how anything is set up, run, called or decided need none.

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

## What is and isn't a doc

A doc is **internal knowledge about the project**: how it's built, run,
deployed, tested and called, why it is the way it is, and reference facts.

| Thing | Where it goes | Watson reads it as a doc? |
|---|---|---|
| Architecture, setup, deploy, runbooks, API references, specs, decisions, research notes | `docs/` | Yes |
| Project front page (what it is, quick start, link to `docs/README.md`) | `README.md` at the repo root | Yes, as the project's front page |
| Instructions for Claude sessions (conventions, commands, rules) | `CLAUDE.md` | No |
| Tasks, todo lists, checklists of work still to do | `TASKS.md` / `tasks/*.md` (`watson-tasks` skill) | No |
| Website / app content shown to users (blog posts, guides on the site, legal pages, product pages, content collections, store listings) | wherever the site needs it | No |
| `CHANGELOG.md`, `LICENSE`, `CONTRIBUTING.md`, generated API docs, vendored or build output, `.claude/` memory | where they are | No |

If the site itself already uses `docs/` for public content (Docusaurus, a
content collection), put internal docs in `dev-docs/` instead and follow every
rule below with `dev-docs/` in place of `docs/`. Never mix the two.

## Layout

```
README.md                      project front page; links to docs/README.md
docs/
  README.md                    the index (required)
  architecture.md
  setup.md
  deploy.md
  testing.md
  api/
    events-batch.md
    user-profile.md
  addons/                      one folder per area / app / service in a monorepo
    mail-my-sheets.md
  decisions/
    2026-12-20-one-repo-for-all-addons.md
```

- Folder: `docs/` at the repo root, lower case (never `Docs/`, `doc/`,
  `documentation/`).
- One topic per file. A reader looking for "how do we deploy" should land on
  one file, not three.
- File names: lower-case kebab-case, `.md`, short and descriptive:
  `deploy-firebase.md`, not `DEPLOY_FIREBASE.md`, `Deploy Firebase.md`,
  `deploy.markdown` or `doc1.md`. No numbering prefixes (`01-setup.md`). No
  dates, except decision records.
- Subfolders, one level normally, two at most. Two kinds:
  - **Area folders** mirror the repo's own structure: one per app, service or
    package in a monorepo (`docs/addons/`, `docs/ios/`, `docs/server/`). Create
    one as soon as an area has a doc, even if it's the only file, so every
    area's docs live in the same place: `docs/addons/mail-my-sheets.md`.
  - **Topic folders** group docs by kind across the repo (`api/`, `ops/`).
    Create one only once it would hold 2 or more docs; until then the doc sits
    at the top of `docs/` (`docs/hmac.md`, moved into `docs/api/` when a second
    API doc arrives; fix links then).
  - `decisions/` is always a folder, from the first record.
- Images and diagrams: `docs/images/` (or next to the doc in its area folder),
  referenced with relative paths. Prefer Mermaid code blocks or text diagrams
  over images when they're enough; they stay editable and searchable.
- Keep paths stable. Watson identifies a doc by its path, so a rename is a new
  doc for Watson (the old one disappears). Rename only when the name is
  actually misleading.

### Docs that must stay next to the code

Some files have to stay where tools expect them (a README in each package of a
monorepo, shown by GitHub and npm). Keep those short (what it is, how to run
it, a link to its doc in `docs/`) and put the real explanation in `docs/`.
If such a file genuinely is the documentation and moving it would hurt, list it
under `include` in the index frontmatter (below) so Watson reads it too. Files
listed in `include` need no frontmatter; Watson takes the first `# heading` as
the title.

**Boilerplate READMEs** (the text a template or generator left behind: "This
template provides a minimal setup to get React working in Vite…", the
create-react-app or Xcode defaults) aren't documentation. Replace them with a
short front page: what this part is (one or two sentences), how to run or build
it (the real commands), and a link to its doc in `docs/`. Never list them under
`include`. Replacing generated boilerplate doesn't count as deleting content.

## The index: docs/README.md

```markdown
---
project: 8apps Workspace add-ons
type: index
updated: 2026-12-26
include:
  - addons/*/README.md: one overview per add-on (kept next to its code)
---

# Docs

Internal documentation for the 8apps Workspace add-ons. Tasks are in
[TASKS.md](../TASKS.md); instructions for Claude are in [CLAUDE.md](../CLAUDE.md).

## Start here
| Doc | What it covers |
|---|---|
| [architecture.md](architecture.md) | How the add-ons, the shared code and the backend fit together. |
| [setup.md](setup.md) | Getting a machine ready: accounts, tools, `npm install`, clasp login. |

## Operations
| Doc | What it covers |
|---|---|
| [deploy.md](deploy.md) | How a change reaches Marketplace users: versions, `deploy:prod`, the live deployment rule. |

## API
| Doc | What it covers |
|---|---|
| [api/events-batch.md](api/events-batch.md) | `POST /v1/events/batch`: body, idempotency, replies. |

## Decisions
| Date | Decision |
|---|---|
| 2026-12-20 | [All add-ons live in one repo](decisions/2026-12-20-one-repo-for-all-addons.md) |
```

- Frontmatter keys: `project` (the product or client name as Awadesh uses it,
  same as TASKS.md), `type: index`, `updated`, optional `include` (paths or
  globs relative to the repo root, each with a short note).
- Body: one or two sentences on what the docs cover, then tables grouped by
  section (Start here, Operations, API, one section per area, Decisions). Each
  row: a relative link and one line on what the doc covers, specific enough
  that a reader knows whether to open it.
- Every doc in `docs/` appears in the index exactly once. Add the row when you
  add the doc; update the line when the doc's scope changes.

## Frontmatter of every doc

```markdown
---
title: Deploying to the Marketplace
type: runbook
summary: How a change reaches Marketplace users, from npm run deploy:prod to a new Marketplace version.
tags: deploy, marketplace
status: current
updated: 2026-12-26
---

# Deploying to the Marketplace
```

| Key | Required | Value |
|---|---|---|
| `title` | yes | Plain title, sentence case, no project name prefix ("Deploying to the Marketplace", not "8apps – DEPLOY"). |
| `type` | yes | One of the types below. |
| `summary` | yes | One sentence (under ~200 characters): what a reader learns or can do with this doc. Watson shows it in lists and search results. |
| `tags` | no | Short lower-case labels, comma-separated (`deploy, firebase`). Reuse tags already used in this repo's docs and tasks; no near-duplicates (`ios`, not `iOS-app`). |
| `status` | no (default `current`) | `current` · `draft` (being written, may be incomplete) · `outdated` (known to be wrong or obsolete, kept for history) · `superseded` (decisions only, with `superseded-by`). |
| `updated` | yes | YYYY-MM-DD of the last change to the content (not typo fixes). |
| `superseded-by` | decisions only | Path of the newer decision, relative to `docs/`. |

- The body starts with `# <title>`, the same text as `title`.
- No other keys. Watson ignores unknown keys, so they'd only drift.
- Change `updated` whenever the content changes, and the index's `updated`
  whenever a doc is added, removed or re-scoped.

## Types

Pick the one that matches what the reader wants to do. If a doc needs two
types, it is probably two docs.

| Type | The reader wants to… | Examples |
|---|---|---|
| `overview` | understand how the whole thing (or one area) fits together | architecture, data model, how the services talk |
| `guide` | learn how to do something, with explanation | setup, adding a new add-on, writing tests |
| `runbook` | carry out an operational procedure, step by step, often under pressure | deploy, release, rotate a key, restore a backup, renew a token |
| `reference` | look up facts | API endpoints and payloads, env vars, config keys, service URLs, accounts and projects, limits and quotas |
| `spec` | know what is being built or must be true | a feature's requirements, an API contract agreed with a client |
| `decision` | know why something is the way it is | decision records (see below) |
| `notes` | anything that doesn't fit yet | research, investigation results, comparisons, meeting outcomes worth keeping |

### Suggested sections per type

Use these as a starting shape, not a form to fill; leave out what doesn't apply.

- **overview**: what it is (2–3 sentences) · the parts (a diagram or list) · how
  a request / job / sync flows through them · where each part lives in the repo ·
  what's out of scope.
- **guide**: what you'll end up with · prerequisites · steps (numbered, with
  commands) · how to check it worked · common problems.
- **runbook**: when to use it · before you start (access, tools) · steps,
  numbered, each with the exact command and what you should see · how to verify ·
  how to roll back · who / what to contact if it fails.
- **reference**: one table or list per group, scannable; each entry with what it
  is, its value or shape, and where it's defined in the code.
- **spec**: goal · requirements (numbered, testable) · out of scope · open
  questions · status of implementation (with tasks in TASKS.md, not here).
- **notes**: question · findings · conclusion / recommendation · date it was true.

## Decisions

A decision record captures a choice that someone would otherwise question or
undo later. One per decision, in `docs/decisions/YYYY-MM-DD-short-title.md`
(the date the decision was made).

```markdown
---
title: All add-ons live in one repo
type: decision
summary: One repo for every add-on so shared code and the backend contract change together.
tags: repo
status: current
updated: 2026-12-20
---

# All add-ons live in one repo

**Decided:** 2026-12-20, by Awadesh.

## Context
What problem or question forced a choice, and the constraints.

## Options considered
- **One repo** – …
- **One repo per add-on** – …

## Decision
What was chosen, in one or two sentences.

## Consequences
What this makes easier or harder; what must now be true; follow-up work (as tasks in TASKS.md).
```

- Decisions are history: don't rewrite one when things change. Write a new
  decision, set the old one's `status: superseded` and `superseded-by:`, and add
  a line at its top pointing to the new one.
- Small decisions that only affect one doc's subject can live in that doc
  ("Why: …"). Write a record when the choice spans areas or is likely to be
  questioned.
- During setup, don't pull decisions out of existing docs on your own. List
  the candidates in the setup plan (step 3) and write records only for the
  ones Awadesh picks; the rest stay as "Why:" lines where they are.

## Writing rules

- **Write the present state.** Docs say how things are now, not how they got
  here. History lives in git and in decision records. Remove "we used to…",
  "new:", "as of last week" when you edit.
- **Wrong, history, or obsolete: three different cases.**
  - **Wrong** (says something that isn't true now): fix it if you can verify
    the truth from the code, config or command output. If you can't, keep the
    text and add `Unverified: …` saying what doesn't add up, or set
    `status: draft`. Never silently delete a fact you merely doubt.
  - **History that no longer matters** (dated change logs, "2026-11-03: moved
    to v2", retired IDs nothing refers to any more, finished rollout or
    migration plans, old workarounds for problems that are gone): remove it.
    It's in git. If the *reason* behind it still matters, keep one "Why:" line
    or write a decision record instead. Still-used mappings (a legacy-ID table
    the code reads) are current facts, not history: keep them.
  - **A whole doc that's obsolete** (the feature or service is gone): set
    `status: outdated` and add a line at the top saying what replaced it. Don't
    delete the file without Awadesh's OK.
- **Be concrete.** Exact commands in fenced code blocks (with the language),
  real paths, real file names, real URLs, real env var names, expected output
  when it helps. A reader should be able to follow a runbook without reading
  the code.
- **Absolute dates** (2026-12-26), never "yesterday", "next sprint", "recently".
  Times with a timezone (IST unless stated otherwise).
- **Link, don't copy.** Link to other docs with relative paths
  (`[deploy](deploy.md)`, `[../TASKS.md](../TASKS.md)`) and to code with repo
  paths (`src/api/events.js`). Say each thing in one place; if two docs need it,
  one links to the other.
- **Short.** Most docs are 30–300 lines. Past ~400 lines, split by subtopic and
  link the parts from the index. Lead with what most readers need; put edge
  cases and background at the end.
- **Plain language.** Short sentences, sentence-case headings (`##` for
  sections, `###` below; only one `#`), tables for anything with columns, lists
  for steps. No marketing tone, no emoji.
- **Self-contained.** Don't assume the reader has this chat, the code open, or
  knows the project's jargon; define an acronym the first time.
- **No tasks in docs.** Work still to do goes in TASKS.md (`watson-tasks`
  skill). A spec may say what's not built yet; the tasks themselves live in
  TASKS.md. No task IDs, ticket numbers or links to Watson in docs.
- **Mark uncertainty.** If something is unverified, say so ("not tested on
  GitLab"); if a whole doc is incomplete, `status: draft`.

## Never

- **Never put secrets in docs**: no keys, tokens, passwords, private URLs with
  credentials, customer data or personal data. Repos may be public, and Watson
  makes docs searchable to everyone with access to the project. Write *where* a
  secret lives instead: "`STRIPE_KEY` in `.env`", "Keychain item
  `watson-gitlab`", "1Password: 8apps / Firebase admin".
- **Never delete a doc file or remove current content** unless Awadesh agrees,
  or the content moved into another doc in the same change (say where in the
  commit message). Removing history that no longer matters, and fixing wrong
  facts, is editing, not deleting (see "Wrong, history, or obsolete").
- **Never rename or move docs casually** (Watson tracks them by path; links
  break). When you must, fix every link to it in the same change (`grep -rn
  "old-name.md"` across the repo, including CLAUDE.md, READMEs and code
  comments).
- **Never document from memory or guesswork.** Check the code, config or
  command output before writing a fact down.

## Relation to README.md and CLAUDE.md

- **README.md** (root) is the front page: what the project is (2–3 sentences),
  a quick start (a few commands), and a link to `docs/README.md`. Long setup or
  architecture sections in a README move to `docs/` with a link left behind.
- **CLAUDE.md** tells Claude how to work in the repo: conventions, commands,
  rules, gotchas. It links to docs for detail rather than repeating them
  ("Deploy: see docs/deploy.md").
- **The rule: facts live in docs, instructions live in CLAUDE.md.** This holds
  for the root CLAUDE.md and for area CLAUDE.md files (`addons/<name>/CLAUDE.md`)
  alike.
  - A fact is true whoever reads it: module maps, architecture, data model, API
    shapes, agreed behaviour ("Decided: an empty sheet sends no mail"), limits,
    URLs. Move facts to `docs/` (area facts to that area's doc, e.g.
    `docs/addons/<name>.md`; agreed behaviour is a `spec`).
  - An instruction only makes sense to Claude: "run `npm test` before
    committing", "never edit generated files in `dist/`", "use the
    `8apps-gws-deploy` skill to deploy". Keep instructions in CLAUDE.md.
  - "Claude needs it every session" is not a reason to keep facts in CLAUDE.md:
    the area CLAUDE.md says which docs to read before working there ("Before
    changing this add-on, read docs/addons/<name>.md"), and this skill already
    has Claude read the area's docs at the start of work. A one-line summary
    next to the pointer is fine; the detail lives only in the doc.

## How Watson uses these files

So you know what matters to it:

- It reads the default branch only: `docs/**/*.md` (or `dev-docs/`), the files
  under `include`, and the root `README.md` (the project's front page).
- Each file is one page, identified by its path. `title`, `type`, `summary`,
  `tags`, `status` and `updated` come from the frontmatter; the rest is
  rendered as Markdown. Subfolders become sections of the project's doc tree.
- Docs are read-only in Watson: to change one, change the file in the repo.
- A doc removed from the repo disappears from Watson. `outdated` and
  `superseded` docs are shown but marked, and ranked last in search.

## Setup (repo without docs/, or with messy docs)

Do this as one piece of work, and show Awadesh the plan before moving files.

1. **Inventory.** List every Markdown and text doc in the repo, excluding
   `node_modules/`, `vendor/`, virtualenvs, build output (`out/`, `dist/`,
   `build/`), `.git/`, `.claude/`:
   ```sh
   git ls-files '*.md' '*.markdown' '*.txt' | grep -vE '(^|/)(node_modules|vendor|dist|build|out)/'
   ```
2. **Classify each file** using "What is and isn't a doc": doc / README to keep
   / CLAUDE.md / tasks / site content / ignore. Look inside the file, not just
   its name: a `NOTES.md` may be half tasks, half docs.
3. **Plan the moves** and show Awadesh a table before touching anything:

   | Now | Becomes | Type | Notes |
   |---|---|---|---|
   | `Docs/testing.md` | `docs/testing.md` | guide | |
   | `HMAC.md` | `docs/api/hmac.md` | reference | linked from 2 READMEs |
   | `addons/contact-extractor/TODO.md` | tasks in `tasks/contact-extractor.md` | – | pointer left in place |
   | `addons/*/README.md` | stay; listed under `include` | – | |
   | CLAUDE.md "Architecture" section | `docs/architecture.md` | overview | pointer left in CLAUDE.md |

   Under the table, list: decision-record candidates (see "Decisions"),
   boilerplate READMEs you'll replace, and pointer-only files you'll delete.
   Wait for his OK; moving files can break scripts, links and tooling.
4. **Move with history, in a commit of its own**: `git mv` only, no content
   edits, then commit ("Docs: move to docs/ (renames only)"). Git detects a
   rename by similarity, so a file that is moved *and* heavily rewritten in one
   commit shows as deleted + added and `git log --follow` loses its past.
   Steps 5–12 (frontmatter, rewrites, links, index) go in a second commit.
   On case-insensitive macOS, rename `Docs/` → `docs/` in two steps:
   `git mv Docs docs-tmp && git mv docs-tmp docs`. Rename files to kebab-case
   in the same first commit. Links are broken between the two commits; that's
   fine as long as both are pushed together.
5. **Add frontmatter** to every doc (title, type, summary, tags, status,
   updated = today) and make the body start with the matching `# title`. Read
   each doc while doing it: mark wrong or obsolete parts (`status: outdated`, or
   fix them if you can verify the truth from the code).
6. **Split and merge** where needed: one topic per file. Split a doc that covers
   several topics; merge two that cover the same one (keep all content).
7. **Move todo lists into tasks** (`watson-tasks` skill): every open item from
   `TODO.md`, checklists in docs or README sections becomes a task; leave a
   one-line pointer to TASKS.md where the list was (a section of a README or
   doc). Don't drop any. A file that ends up as nothing but a pointer
   (a `TODO.md` saying "moved to TASKS.md"), or already is one, is deleted:
   it holds no content, and TASKS.md is where every session looks. List these
   deletions in the move table.
8. **Fix links**: search the repo for every old path (`grep -rn
   "Docs/\|HMAC.md"` etc.), including code comments, scripts, CLAUDE.md,
   READMEs, package.json, CI config and task files, and update them. Update
   paths in the notes of Done tasks too: fixing a link doesn't change the task,
   and Watson shows those notes.
9. **Repoint instructions that send knowledge to the old places.** Skills,
   CLAUDE.md files and Claude's memory often say where to write things ("record
   decisions in the add-on's CLAUDE.md", "add notes to Docs/"). Find them:
   ```sh
   grep -rn -i -E "claude\.md|docs?/|readme|todo\.md|record (the )?decision|document" \
     .claude/ skills/ CLAUDE.md */CLAUDE.md */*/CLAUDE.md 2>/dev/null
   ```
   - In the repo (`.claude/skills/`, `skills/`, CLAUDE.md files): update them
     to this skill's places (facts → `docs/`, decisions → `docs/decisions/`,
     work → TASKS.md).
   - Claude's own memory for this repo (`~/.claude/projects/<repo>/memory/`):
     update the entries that point at old places.
   - Anything else outside the repo (global skills, other repos): don't edit;
     list it for Awadesh in the final report.
10. **Write `docs/README.md`** (the index) with every doc in it.
11. **Trim README.md and CLAUDE.md**: move long reference sections to docs,
    leave pointers (see "Relation to README.md and CLAUDE.md").
12. **Add the Documentation section to the repo's CLAUDE.md** (create it if
    missing) so every session picks the format up:

    ```markdown
    ## Documentation
    Docs live in docs/ (index: docs/README.md), in the format of the
    `watson-docs` skill. Read the index at the start of work; update the docs
    in the same change whenever setup, deploy, APIs, architecture or a decision
    changes.
    ```
13. **Check before committing**: every doc has the required frontmatter keys
    and is in the index, and every relative link in the repo's Markdown
    resolves. Run all three and fix what they print:
    ```sh
    # docs missing required frontmatter keys (the index has its own keys)
    for f in $(git ls-files 'docs/*.md' | grep -v '^docs/README.md$'); do
      for k in title type summary updated; do
        awk 'NR==1&&$0!="---"{exit} NR>1&&$0=="---"{exit} NR>1' "$f" | grep -q "^$k:" || echo "$f: no $k"
      done
    done
    # docs not listed in the index
    for f in $(git ls-files 'docs/*.md' | grep -v '^docs/README.md$'); do
      grep -q "(${f#docs/})" docs/README.md || echo "not in index: $f"
    done
    # broken relative links in any tracked Markdown file (code skipped)
    python3 - <<'PY'
    import pathlib, re, subprocess
    files = subprocess.run(["git", "ls-files", "*.md"], capture_output=True, text=True).stdout.split()
    for f in files:
        if re.search(r"(^|/)(node_modules|vendor|dist|build|out)/", f):
            continue
        text = re.sub(r"```.*?```", "", pathlib.Path(f).read_text(errors="ignore"), flags=re.S)
        text = re.sub(r"`[^`\n]*`", "", text)  # inline code: examples, not links
        for m in re.finditer(r"\]\(<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)", text):
            target = m.group(1).split("#")[0]
            if target and not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", target) \
                    and not (pathlib.Path(f).parent / target).exists():
                print(f"{f}: broken link {m.group(1)}")
    PY
    ```
14. **Commit** the second change ("Docs: watson-docs format: frontmatter,
    index, links"), with the move table in the commit message body. End with a
    short report to Awadesh: what moved, what was marked unverified or
    outdated, things outside the repo that still point at old places (step 9),
    and anything in this skill that didn't fit the repo.
