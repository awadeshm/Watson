"""The always-on Watson service (launchd: com.watson.service).

One process runs the source scheduler (every 10 minutes) and the HTTP app
(board, MCP server + its OAuth endpoints, webhooks), listening on 127.0.0.1
only; Cloudflare Tunnel publishes it.
"""
import hashlib
import hmac
import json
import logging
import os
import threading
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles

from watson import db, heartbeat, logs
from watson.core import WatsonError
from watson.core import tasks
from watson.sources import calendar, emailtasks, meetings, projectmeta, sync, whatsapp
from starlette.routing import Route

from watson import mcp_server
from watson.web import auth, oauth, routes

log = logging.getLogger("watson.service")

HOST = os.environ.get("WATSON_HOST", "127.0.0.1")
PORT = int(os.environ.get("WATSON_PORT", "8766"))
SYNC_INTERVAL = int(os.environ.get("WATSON_SYNC_INTERVAL", "600"))
RUN_SCHEDULER = os.environ.get("WATSON_SCHEDULER", "1") != "0"
AUTO_ARCHIVE_DAYS = int(os.environ.get("WATSON_AUTO_ARCHIVE_DAYS", "7"))  # 0 = off
FIRST_SYNC_DELAY = 20
GITHUB_POLL = int(os.environ.get("WATSON_GITHUB_POLL_INTERVAL", "3600"))  # repos with a webhook

_stop = threading.Event()
_wake = threading.Event()


def _scheduler() -> None:
    """Sync every source every SYNC_INTERVAL; request_sync() wakes it early."""
    conn = db.connect()
    _wake.wait(FIRST_SYNC_DELAY)
    while not _stop.is_set():
        trigger = "on_demand" if _wake.is_set() else "schedule"
        _wake.clear()
        try:
            # GitHub repos with a push webhook: re-checked hourly on schedule, at once on push
            results = sync.sync_all(conn, trigger, covered_every=GITHUB_POLL if trigger == "schedule" else 0)
            for r in results:
                if r["status"] != "skipped":
                    log.info("%s sync %s: %s %s", trigger, r["source"], r["status"], r["summary"])
            heartbeat.ping(results)  # an outside monitor emails me when these stop
        except Exception:
            log.exception("scheduler pass failed")
        try:
            for r in meetings.process_pending(conn):
                log.info("meeting notes %s: %s", r["note"], r.get("summary") or r["status"])
            calendar.link(conn)
            for r in meetings.write_pending_minutes(conn):
                log.info("minutes %s: %s", r["meeting"][:60], r.get("error") or r["status"])
        except Exception:
            log.exception("meeting notes pass failed")
        try:
            for r in emailtasks.process_pending(conn):
                log.info("email %s: %s", r["thread"][:60], r.get("summary") or r.get("error"))
        except Exception:
            log.exception("email tasks pass failed")
        try:
            for r in whatsapp.process_pending(conn):
                log.info("whatsapp %s: %s", r["chat"][:60], r.get("summary") or r.get("error"))
        except Exception:
            log.exception("whatsapp pass failed")
        try:
            archived = tasks.auto_archive(conn, AUTO_ARCHIVE_DAYS)
            if archived:
                log.info("auto-archived %d done tasks: %s", len(archived), ", ".join(archived))
        except Exception:
            log.exception("auto-archive failed")
        try:
            for r in projectmeta.refresh(conn):
                log.info("project meta: %s", r)
        except Exception:
            log.exception("project meta pass failed")
        _wake.wait(SYNC_INTERVAL)


def request_sync() -> None:
    _wake.set()


class _MCPEndpoint:
    """ASGI endpoint for /mcp that forwards to the MCP app built at startup
    (the SDK's session manager can only run once per app instance)."""
    app = None

    async def __call__(self, scope, receive, send):
        if self.app is None:
            raise RuntimeError("MCP server not started")
        await self.app(scope, receive, send)


_mcp = _MCPEndpoint()


@asynccontextmanager
async def lifespan(app: FastAPI):
    from watson.core import users
    conn = db.connect()
    try:
        users.seed(conn)  # owner + WATSON_BOARD_USERS; ownerless personal data -> owner
    finally:
        conn.close()
    if RUN_SCHEDULER:
        threading.Thread(target=_scheduler, name="watson-scheduler", daemon=True).start()
    _mcp.app = mcp_server.http_app()
    log.info("Watson service up on %s:%s (sync every %ss)", HOST, PORT, SYNC_INTERVAL)
    async with mcp_server.server.session_manager.run():
        yield
    _mcp.app = None
    _stop.set()
    _wake.set()


app = FastAPI(title="Watson", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.middleware("http")(auth.board_guard)
app.mount("/static", StaticFiles(directory=routes.HERE / "static"), name="static")
app.include_router(routes.router)
app.include_router(oauth.router)
app.router.routes.append(Route("/mcp", endpoint=_mcp))


@app.get("/healthz")
def healthz():
    conn = db.connect()
    try:
        sources = conn.execute("SELECT name, last_success_at, last_error FROM sources"
                               " WHERE enabled = 1").fetchall()
        return {"ok": True, "sources": [dict(s) for s in sources]}
    finally:
        conn.close()


@app.post("/hooks/meetings")
async def meetings_webhook(request: Request):
    """Meeting notes pushed by the Workspace collector (Apps Script) or other tools.
    Auth: Authorization: Bearer $WATSON_INGEST_TOKEN. Body: {channel, content, title,
    started_at, sender, account, external_id}. Processing happens in the scheduler."""
    token = os.environ.get("WATSON_INGEST_TOKEN")
    if not token:
        raise HTTPException(404)
    got = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(got.encode(), token.encode()):
        raise HTTPException(401, "bad token")
    b = await request.json()
    conn = db.connect()
    try:
        note = meetings.ingest(conn, b.get("channel", "email"), b.get("content", ""), title=b.get("title") or "",
                               started_at=b.get("started_at"), sender=b.get("sender"), account=b.get("account"),
                               external_id=b.get("external_id"))
    except WatsonError as e:
        raise HTTPException(400, str(e)) from None
    finally:
        conn.close()
    if not note["duplicate"]:
        request_sync()
    return {"id": note["id"], "duplicate": note["duplicate"]}


@app.post("/hooks/github")
async def github_webhook(request: Request):
    """GitHub push webhook (optional). Set WATSON_GITHUB_WEBHOOK_SECRET to enable.
    A push syncs only the pushed repo (the usual cheap check), in the background."""
    secret = os.environ.get("WATSON_GITHUB_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(404)
    body = await request.body()
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, request.headers.get("X-Hub-Signature-256", "")):
        raise HTTPException(401, "bad signature")
    if request.headers.get("X-GitHub-Event") != "push":
        return {"ok": True}  # e.g. the "ping" GitHub sends when a hook is added
    repo = ((json.loads(body or b"{}").get("repository") or {}).get("full_name") or "")
    if repo:
        threading.Thread(target=_sync_pushed, args=(f"github.com/{repo}",), daemon=True).start()
    return {"ok": True}


def _sync_pushed(locator: str) -> None:
    """A push: sync just that repo (its sources), not everything."""
    conn = db.connect()
    try:
        for r in sync.sync_locator(conn, locator, trigger="webhook"):
            if r["status"] != "skipped":
                log.info("push sync %s: %s %s", r["source"], r["status"], r["summary"])
    except Exception:
        log.exception("push sync %s failed", locator)
    finally:
        conn.close()


def main() -> None:
    logs.setup()
    uvicorn.run(app, host=HOST, port=PORT, log_config=None, proxy_headers=True,
                forwarded_allow_ips="127.0.0.1")


if __name__ == "__main__":
    # Run the importable module, not this __main__ copy: the board's Sync button
    # (routes -> `from watson import service`) must wake the scheduler that's running.
    from watson import service as _service
    _service.main()
