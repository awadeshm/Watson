"""Run source syncs: scheduled (every 10 min), on demand (sync_now) or by webhook.

A failed run changes nothing (AI and parsing happen before the write
transaction), records the error on the run and the source, and leaves the
last good data in place for the board and morning overview to show.
"""
import fcntl
import json
import logging
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from watson import config
from watson.core import SourceBusy, runs
from watson.core.projects import get_source, list_sources, update_source
from watson.db import now, transaction
from watson.model import watson
from watson.sources import ghhooks, matching, registry

log = logging.getLogger(__name__)
BUSY_GRACE = timedelta(hours=2)  # a source refusing for now (quota) is an error only after this


@contextmanager
def _source_lock(source_id: int):
    """Cross-process lock so the scheduler, CLI and MCP never sync one source twice at once."""
    lock_dir = config.DATA_DIR / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    with open(lock_dir / f"source-{source_id}.lock", "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def sync_source(conn, source_id: int, trigger: str = "manual", force: bool = False) -> dict:
    source = get_source(conn, source_id)
    with _source_lock(source_id) as locked:
        if not locked:
            return {"source": source["name"], "status": "busy", "summary": "a sync is already running"}
        adapter = registry.adapter(source["kind"])
        actor = watson(source["kind"])
        run_id = runs.start(conn, "sync", source_id, trigger)
        update_source(conn, source_id, last_run_at=now())
        try:
            snapshot = adapter.check(conn, source, force=force)
            if snapshot is None:
                runs.finish(conn, run_id, "skipped", "no task changes")
                update_source(conn, source_id, last_success_at=now(), last_error=None)
                return {"source": source["name"], "status": "skipped", "summary": "no task changes"}
            source = get_source(conn, source_id)  # extract may have been preceded by state updates
            items = adapter.extract(conn, source, snapshot, run_id)
            summary = matching.reconcile(conn, actor, source, items, run_id)
            with transaction(conn):
                conn.execute(
                    "INSERT INTO snapshots (source_id, run_id, taken_at, revision, content_hash, payload)"
                    " VALUES (?,?,?,?,?,?)",
                    (source_id, run_id, now(), snapshot.revision, snapshot.content_hash,
                     json.dumps(snapshot.payload)))
                state = {**get_source(conn, source_id)["state"],
                         "content_hash": snapshot.content_hash, "revision": snapshot.revision}
                update_source(conn, source_id, state=state, last_success_at=now(), last_error=None)
            text = (f"{summary['items']} items: {summary['created']} new, {summary['updated']} updated,"
                    f" {summary['removed']} removed, {summary['ai_matched']} AI-matched")
            runs.finish(conn, run_id, "ok", text)
            log.info("sync %s: %s", source["name"], text)
            return {"source": source["name"], "status": "ok", "summary": text, **summary}
        except SourceBusy as e:
            if conn.in_transaction:
                conn.rollback()
            last_ok = get_source(conn, source_id)["last_success_at"] or ""
            lasting = last_ok < (datetime.now(UTC) - BUSY_GRACE).strftime("%Y-%m-%dT%H:%M:%SZ")
            log.warning("sync %s: %s%s", source["name"], e, " (for over 2 h)" if lasting else "")
            update_source(conn, source_id, last_error=f"{e} (no good sync for over 2 h)" if lasting else None)
            runs.finish(conn, run_id, "error" if lasting else "skipped", str(e)[:500])
            return {"source": source["name"], "status": "busy", "summary": str(e)}
        except Exception as e:
            log.exception("sync %s failed", source["name"])
            if conn.in_transaction:
                conn.rollback()
            err = f"{type(e).__name__}: {e}"
            runs.finish(conn, run_id, "error", error=err)
            update_source(conn, source_id, last_error=err)
            return {"source": source["name"], "status": "error", "summary": err}


def sync_all(conn, trigger: str = "schedule", force: bool = False, covered_every: int = 0) -> list[dict]:
    """Sync every enabled source. covered_every (seconds): GitHub repos whose pushes
    reach Watson by webhook are only re-checked this often (a safety net)."""
    cutoff = (datetime.now(UTC) - timedelta(seconds=covered_every)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [sync_source(conn, s["id"], trigger, force)
            for s in list_sources(conn, enabled_only=True) if s["kind"] in registry.ADAPTERS
            and not (covered_every and ghhooks.covered(s) and (s["last_run_at"] or "") > cutoff)]


def sync_project(conn, project_id: int, trigger: str = "on_demand", force: bool = False) -> list[dict]:
    """Sync one project's own sources (its repos); cross-project sources like
    Google accounts aren't included."""
    return [sync_source(conn, s["id"], trigger, force)
            for s in list_sources(conn, project_id=project_id, enabled_only=True) if s["kind"] in registry.ADAPTERS]


def sync_locator(conn, locator: str, trigger: str = "webhook") -> list[dict]:
    """Entry point for push webhooks: sync every source watching this locator."""
    return [sync_source(conn, s["id"], trigger)
            for s in list_sources(conn, enabled_only=True) if s["locator"].lower() == locator.lower()]
