"""Who may reach the board.

Step 3 (before Cloudflare Access is configured): only requests addressed to
localhost are served. Step 4 adds Cloudflare Access JWT verification here.
"""
from fastapi import Request
from fastapi.responses import PlainTextResponse

LOCAL_HOSTS = {"localhost", "127.0.0.1"}


async def board_guard(request: Request, call_next):
    host = (request.headers.get("host") or "").split(":")[0].lower()
    if host not in LOCAL_HOSTS:
        return PlainTextResponse("Forbidden", status_code=403)
    return await call_next(request)
