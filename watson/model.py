"""Shared vocabulary: statuses, project types, priorities, actors, ownership."""
from dataclasses import dataclass

STATUSES = {
    "todo": "To do",
    "in_progress": "In progress",
    "blocked": "Blocked",
    "deferred": "Deferred",
    "done": "Done",
    "archived": "Archived",
}
OPEN_STATUSES = ("todo", "in_progress", "blocked", "deferred")

# Watson may move a status I set only "forward" along this ranking, on source
# evidence. Archived is never set or left by Watson.
STATUS_RANK = {"todo": 0, "deferred": 0, "blocked": 0, "in_progress": 1, "done": 2}

PROJECT_TYPES = {
    "client": "Client",
    "paying": "Paying",
    "own_product": "Own product",
    "personal": "Personal",
}

PRIORITIES = {"urgent": "Urgent", "high": "High", "medium": "Medium", "low": "Low"}
PRIORITY_RANK = {"urgent": 0, "high": 1, "medium": 2, "low": 3}

# Fields that become mine once I set them; Watson never overrides them
# (except status moving forward, see STATUS_RANK).
USER_OWNED_FIELDS = {
    "status", "priority", "due_date", "planned_date", "notes",
    "blocked_reason", "effort_hours", "project_id",
}
# Fields Watson keeps in sync with the source.
WATSON_FIELDS = {"title", "details", "source_id", "source_url", "last_seen_at"}
EDITABLE_TASK_FIELDS = USER_OWNED_FIELDS | {"title"}


@dataclass(frozen=True)
class Actor:
    kind: str  # 'me' or 'watson'
    via: str   # 'board', 'mcp', 'cli', 'git', ...

    @property
    def is_me(self) -> bool:
        return self.kind == "me"


def me(via: str) -> Actor:
    return Actor("me", via)


def watson(via: str) -> Actor:
    return Actor("watson", via)


def task_ref(task_id: int) -> str:
    return f"W-{task_id}"


def parse_task_ref(ref: str | int) -> int:
    s = str(ref).strip().upper()
    return int(s[2:] if s.startswith("W-") else s)
