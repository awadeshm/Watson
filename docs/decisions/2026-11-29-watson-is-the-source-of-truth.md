---
title: Watson is the source of truth for tasks
type: decision
summary: Repo task files, sheets, mail and chats are inputs; a person's decisions in Watson outrank anything a source says later.
tags: tasks, ownership
status: current
updated: 2026-11-29
---

# Watson is the source of truth for tasks

**Decided:** 2026-11-29, by Awadesh.

## Context
Tasks come from many places (repo TASKS.md files first, then sheets, meetings,
email, WhatsApp). When a task disappeared from its repo, the first version could
only archive it or keep it, as if the repo were the master list.

## Options considered
- **Mirror the sources**: Watson shows whatever the sources say now. Simple,
  but every decision made in Watson is lost on the next scan.
- **Watson is the master, sources are evidence**: sources feed Watson; Watson
  keeps the decisions.

## Decision
Watson is the final truth. Git files and every other source are inputs: they
create tasks and add evidence, but never override what a person decided in Watson.

## Consequences
- Fields a person sets become theirs and syncs never override them
  ([task-ownership.md](../task-ownership.md)); Watson may only move a status forward.
- A task gone from its source waits for review: Mark done, Keep open or Archive.
- Every source is designed as evidence feeding Watson, never as a mirror.
