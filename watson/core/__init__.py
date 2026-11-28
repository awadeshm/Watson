"""Watson's core logic. Every interface (board, MCP, CLI, source adapters)
reads and writes watson.db through these modules, never with ad-hoc SQL, so
ownership rules, dedup and the activity log apply everywhere."""


class WatsonError(ValueError):
    """A request Watson refuses (bad input, unknown id). Message is user-facing."""
