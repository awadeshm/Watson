"""Source adapter registry. Register new adapters  here."""
from watson.core import WatsonError
from watson.core.projects import get_source
from watson.sources.base import SourceAdapter
from watson.sources.git import GitAdapter
from watson.sources.google import GoogleAdapter
from watson.sources.gsheet import SheetAdapter
from watson.sources.whatsapp import WhatsAppAdapter

ADAPTERS: dict[str, SourceAdapter] = {a.kind: a for a in (GitAdapter(), GoogleAdapter(), SheetAdapter(), WhatsAppAdapter())}


def adapter(kind: str) -> SourceAdapter:
    try:
        return ADAPTERS[kind]
    except KeyError:
        raise WatsonError(f"No adapter for source kind {kind!r}") from None


def resolve_review(conn, actor, review: dict, decision: str) -> None:
    adapter(get_source(conn, review["source_id"])["kind"]).resolve_review(conn, actor, review, decision)
