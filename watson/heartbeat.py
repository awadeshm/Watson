"""Heartbeat to an outside monitor (e.g. healthchecks.io), so I hear when Watson stops syncing.

While the Mac Mini is offline Watson can't warn anyone itself, so after every scheduler pass it
pings `WATSON_HEARTBEAT_URL` (unset = off). A pass where every sync failed pings `<url>/fail`
instead. The monitor emails me when pings stop (Mac down, no network, service stuck) or report a
failure. One broken source doesn't count: that shows as a banner on the board. Nothing but the
counts is sent.
"""
import logging
import os

import httpx

log = logging.getLogger("watson.heartbeat")


def status(results: list[dict]) -> bool:
    """True unless the pass tried sources and every one failed (no network, expired auth...)."""
    return not results or any(r["status"] != "error" for r in results)


def ping(results: list[dict], url: str | None = None) -> None:
    url = (url if url is not None else os.environ.get("WATSON_HEARTBEAT_URL", "")).strip().rstrip("/")
    if not url:
        return
    ok = status(results)
    failed = sum(r["status"] == "error" for r in results)
    try:
        httpx.post(url if ok else f"{url}/fail", timeout=10,
                   content=f"{len(results)} sources, {failed} failed".encode())
    except httpx.HTTPError as e:
        log.info("heartbeat not sent: %s", e)  # offline: the missing ping is the alert
