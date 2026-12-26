---
title: Watson never writes to repos
type: decision
summary: Watson reads its own bare mirrors in data/repos/ and never touches working copies or pushes anything.
tags: git, sources
status: current
updated: 2026-11-28
---

# Watson never writes to repos

**Decided:** 2026-11-28, by Awadesh.

## Context
Watson reads task files and docs from many repos, most of them worked on daily
in `~/KrankyKoder/*` by people and Claude sessions. Watson could also write
task status back to the files.

## Options considered
- **Two-way sync**: Watson edits TASKS.md and pushes. Keeps the files current,
  but competes with people's own edits, needs write access to every repo and
  makes merge conflicts Watson's problem.
- **Read only**: Watson reads mirrors and keeps its own state.

## Decision
Read only. Watson keeps bare mirrors (`git clone --mirror`) in `data/repos/`,
reads them with `git show`, and never touches working copies or pushes.

## Consequences
- Decisions made in Watson live in Watson only
  ([2026-11-29-watson-is-the-source-of-truth.md](2026-11-29-watson-is-the-source-of-truth.md)).
- Repo docs are read-only in Watson; they are changed in the repo.
- GitHub needs only read access (gh credential helper); GitLab a `read_repository` token.
