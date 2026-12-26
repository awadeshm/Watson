---
title: Repo docs come from the default branch only
type: decision
summary: Watson reads a repo's docs from its default branch, as it does tasks; docs on other branches show up once merged.
tags: docs, git
status: current
updated: 2026-12-26
---

# Repo docs come from the default branch only

**Decided:** 2026-12-26, by Awadesh.

## Context
Work often sits on a feature branch for a while, and publishing to main just
to update documentation is a nuisance. Watson could read docs from every
active branch (repos have 2 to 3 at most).

## Options considered
- **All active branches**: docs appear sooner, but the same doc can differ
  between branches and there's no reliable way to tell which is current.
- **Default branch only**: one version of every doc, the one that's live.

## Decision
Default branch only, the same rule as tasks. Docs are rolled out one repo at a
time, after the repo's docs are moved into the `watson-docs` format.

## Consequences
- A doc changed on a branch shows in Watson once the branch is merged.
- Watson identifies a doc by its path, so renames are a new page.
- How it works: [docs-feature.md](../docs-feature.md).
