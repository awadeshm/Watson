"""The always-on Watson service (launchd: com.watson.service).

One process runs the source scheduler (every 10 minutes) and the HTTP app
(board, MCP server, webhooks), listening on 127.0.0.1 only; Cloudflare Tunnel
publishes it.
"""
import hashlib
import hmac
import logging
import os
import threading
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles

from watson import db, logs
from watson.sources import sync
from watson.web import auth, routes

log = logging.getLogger("watson.service")

HOST = os.environ.get("WATSON_HOST", "127.0.0.1")
PORT = int(os.environ.get("WATSON_PORT", "8766"))
SYNC_INTERVAL = int(os.environ.get("WATSON_SYNC_INTERVAL", "600"))
FIRST_SYNC_DELAY = 20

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
            for r in sync.sync_all(conn, trigger):
                if r["status"] != "skipped":
                    log.info("%s sync %s: %s %s", trigger, r["source"], r["status"], r["summary"])
        except Exception:
            log.exception("scheduler pass failed")
        _wake.wait(SYNC_INTERVAL)


def request_sync() -> None:
    _wake.set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    thread = threading.Thread(target=_scheduler, name="watson-scheduler", daemon=True)
    thread.start()
    log.info("Watson service up on %s:%s (sync every %ss)", HOST, PORT, SYNC_INTERVAL)
    yield
    _stop.set()
    _wake.set()


app = FastAPI(title="Watson", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.middleware("http")(auth.board_guard)
app.mount("/static", StaticFiles(directory=routes.HERE / "static"), name="static")
app.include_router(routes.router)


@app.get("/healthz")
def healthz():
    conn = db.connect()
    try:
        sources = conn.execute("SELECT name, last_success_at, last_error FROM sources"
                               " WHERE enabled = 1").fetchall()
        return {"ok": True, "sources": [dict(s) for s in sources]}
    finally:
        conn.close()


@app.post("/hooks/github")
async def github_webhook(request: Request):
    """GitHub push webhook (optional). Set WATSON_GITHUB_WEBHOOK_SECRET to enable.
    Pushes only wake the scheduler; it does the usual cheap check."""
    secret = os.environ.get("WATSON_GITHUB_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(404)
    body = await request.body()
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, request.headers.get("X-Hub-Signature-256", "")):
        raise HTTPException(401, "bad signature")
    if request.headers.get("X-GitHub-Event") == "push":
        request_sync()
    return {"ok": True}


def main() -> None:
    logs.setup()
    uvicorn.run(app, host=HOST, port=PORT, log_config=None, proxy_headers=True,
                forwarded_allow_ips="127.0.0.1")


if __name__ == "__main__":
    main()
