---
title: Deleted tasks stay as tombstones
type: decision
summary: Only a person deletes tasks, and a delete hides the task but keeps the row and its links so no source can bring it back.
tags: tasks, ownership
status: current
updated: 2026-12-02
---

# Deleted tasks stay as tombstones

**Decided:** 2026-12-02, by Awadesh.

## Context
Sources sometimes produce false tasks (a misread chat line, a duplicate from a
sheet). Deleting the row would make the next scan create it again, because the
item is still in the source.

## Options considered
- **Hard delete**: simple, but the task comes back on the next sync.
- **Archive**: keeps it, but it still shows in archived views and counts.
- **Tombstone**: hide it everywhere, keep the row and its `task_links`.

## Decision
Tombstone (`tasks.deleted_at`, migration 017). Watson never deletes; only a
person does. Reconcile keeps matching the source item to the tombstone and does nothing.

## Consequences
- Delete has Undo (8 s toast) and `tasks.restore_task`.
- Pages written in Watson's docs use the same pattern.
- Details: [task-ownership.md](../task-ownership.md#deleting).
