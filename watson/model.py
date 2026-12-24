"""Shared vocabulary: statuses, project types, priorities, actors, ownership."""
from dataclasses import dataclass

STATUSES = {
    "todo": "To do",
    "in_progress": "In progress",
    "to_deploy": "To deploy",
    "blocked": "Blocked",
    "deferred": "Deferred",
    "done": "Done",
    "archived": "Archived",
}
OPEN_STATUSES = ("todo", "in_progress", "to_deploy", "blocked", "deferred")

# Watson may move a status I set only "forward" along this ranking, on source
# evidence. Archived is never set or left by Watson.
STATUS_RANK = {"todo": 0, "deferred": 0, "blocked": 0, "in_progress": 1, "to_deploy": 2, "done": 3}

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
    "blocked_reason", "effort_hours", "project_id", "tags", "assignee", "logged_on",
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

