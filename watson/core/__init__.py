"""Watson's core logic. Every interface (board, MCP, CLI, source adapters)
reads and writes watson.db through these modules, never with ad-hoc SQL, so
ownership rules, dedup and the activity log apply everywhere."""


class WatsonError(ValueError):
    """A request Watson refuses (bad input, unknown id). Message is user-facing."""


class SourceBusy(WatsonError):
    """A source refused for now (e.g. an API's per-minute quota): retry on the next pass;
    it becomes a source error only if it lasts (sync.BUSY_GRACE)."""
