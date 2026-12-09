"""The source adapter contract.

A sync of one source is:
  1. adapter.check()   cheap change detection (git fetch + hash of task files).
                       Returns None when nothing task-related changed: no AI runs.
  2. adapter.extract() turn the snapshot into SourceItems (parser or AI).
  3. matching.reconcile() matches items to Watson tasks (fingerprint, then AI),
                       creates / updates / flags removed under the ownership rules.
Adapters never write tasks themselves; reconcile does, through watson.core.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class SourceItem:
    """One task as a source states it, already mapped to Watson's vocabulary."""
    ref: str                       # where in the source, e.g. 'tasks/apple.md'
    title: str
    status: str = "todo"
    priority: str | None = None
    due_date: str | None = None
    blocked_reason: str | None = None
    effort_hours: float | None = None
    done_date: str | None = None   # when the source says it was finished (YYYY-MM-DD)
    tags: list[str] | None = None  # None = the source doesn't say; [] = no tags
    assignee: str | None = None    # None = the source doesn't say; "" = not assigned
    details: str = ""
    url: str | None = None
    project_id: int | None = None  # for cross-project sources; git uses the source's project
    logged_on: str | None = None   # the day it was raised (meeting / message / email date), YYYY-MM-DD
    parent_ref: str | None = None  # another item's ref in this source it is a sub-item of (new tasks only)
    raw: dict = field(default_factory=dict)


@dataclass
class Snapshot:
    content_hash: str              # changes only when task-relevant content changes
    revision: str | None           # e.g. git commit sha
    payload: dict                  # raw content, stored in `snapshots`


class SourceAdapter(ABC):
    kind: str

    @abstractmethod
    def check(self, conn, source: dict, force: bool = False) -> Snapshot | None:
        """Fetch cheaply; return a Snapshot if task content changed (or force), else None."""

    @abstractmethod
    def extract(self, conn, source: dict, snapshot: Snapshot, run_id: int) -> list[SourceItem]:
        """Parse / interpret the snapshot into items. May call the AI layer."""

    def resolve_review(self, conn, actor, review: dict, decision: str) -> None:
        """Handle an adapter-specific review decision (e.g. confirm_task_files)."""
        raise NotImplementedError
