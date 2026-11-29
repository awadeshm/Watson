"""Who may reach Watson over HTTP.

Every request arrives either locally (Host localhost / 127.0.0.1, no Cloudflare
headers: admin access on this Mac) or through the Cloudflare Tunnel:

- watson.awade.sh (board): Cloudflare Access sits in front of it. As a second
  check we verify the Access JWT (Cf-Access-Jwt-Assertion): signature against
  the team's JWKS, audience = the Access application's AUD tag, and the email
  must be WATSON_OWNER_EMAIL or a Watson user (users table, managed in Settings).
  Members get the board and the MCP consent page; Settings and Google connect
  stay owner-only.
- The verified email becomes the current user (core.users) for the request, so
  changes are recorded under that person and their private data stays theirs.
  Missing config means nobody gets in.
- watson-mcp.awade.sh (MCP, not behind Access): only OAuth metadata, client
  registration, the token endpoint, the HMAC-signed GitHub webhook and /mcp,
  which needs a bearer token issued by watson.core.oauth. The OAuth consent
  page lives on the board host, so approving a connection needs Access too.
- anything else: 403.
"""
import logging
import os
import ssl
from functools import lru_cache

import certifi
import jwt
from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse

from watson import db
from watson.core import oauth, users

log = logging.getLogger("watson.auth")

LOCAL_HOSTS = {"localhost", "127.0.0.1"}
BOARD_HOST = os.environ.get("WATSON_BOARD_HOST", "watson.awade.sh")
MCP_HOST = os.environ.get("WATSON_MCP_HOST", "watson-mcp.awade.sh")
MCP_OPEN_PATHS = ("/.well-known/oauth-", "/oauth/register", "/oauth/token", "/hooks/")
OWNER_ONLY_PATHS = ("/settings", "/oauth/google/", "/google/", "/api/google/", "/api/connector/", "/api/users")


def _config() -> tuple[str, str, str]:
    return (os.environ.get("WATSON_ACCESS_TEAM_DOMAIN", "").strip().removeprefix("https://").rstrip("/"),
            os.environ.get("WATSON_ACCESS_AUD", "").strip(),
            os.environ.get("WATSON_OWNER_EMAIL", "").strip().lower())


@lru_cache(maxsize=4)
def _jwks(team_domain: str) -> jwt.PyJWKClient:
    # certifi: this Python has no system CA bundle.
    return jwt.PyJWKClient(f"https://{team_domain}/cdn-cgi/access/certs", lifespan=3600,
                           ssl_context=ssl.create_default_context(cafile=certifi.where()))


def _is_user(email: str) -> bool:
    conn = db.connect()
    try:
        return users.is_allowed(conn, email)
    finally:
        conn.close()


def verify_access_jwt(token: str) -> str:
    """Return the verified email (owner or a Watson user), or raise jwt.PyJWTError / ValueError."""
    team, aud, owner = _config()
    if not (team and aud and owner):
        raise ValueError("Cloudflare Access is not configured")
    key = _jwks(team).get_signing_key_from_jwt(token)
    claims = jwt.decode(token, key.key, algorithms=["RS256"], audience=aud,
                        issuer=f"https://{team}", options={"require": ["exp", "aud", "iss"]})
    email = (claims.get("email") or "").lower()
    if email != owner and not _is_user(email):
        raise ValueError(f"{email or 'no email'} is not allowed")
    return email


def _bearer_ok(request: Request) -> bool:
    scheme, _, token = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return False
    conn = db.connect()
    try:
        grant = oauth.verify_access(conn, token.strip())
        # Grants approved on this Mac carry no email; others must still be Watson users.
        if grant and "@" in grant["email"] and not users.is_allowed(conn, grant["email"]):
            return False
    finally:
        conn.close()
    if grant:
        request.state.user = grant["email"]
    return grant is not None


def _unauthorized() -> JSONResponse:
    meta = f"https://{MCP_HOST}/.well-known/oauth-protected-resource"
    return JSONResponse({"error": "invalid_token", "error_description": "sign in to Watson"}, status_code=401,
                        headers={"WWW-Authenticate": f'Bearer resource_metadata="{meta}"'})


def _forbidden(why: str, request: Request) -> PlainTextResponse:
    log.warning("denied %s %s%s: %s", request.method, request.headers.get("host"), request.url.path, why)
    return PlainTextResponse("Forbidden", status_code=403)


async def board_guard(request: Request, call_next):
    response = await _guard(request, call_next)
    return response


async def _call_as(request: Request, call_next):
    """Run the request with its verified person as the current user."""
    email = getattr(request.state, "user", None)
    token = users.set_current(email if email and "@" in email else None)
    try:
        return await call_next(request)
    finally:
        users.reset(token)


async def _guard(request: Request, call_next):
    host = (request.headers.get("host") or "").split(":")[0].lower()
    via_cloudflare = "cf-connecting-ip" in request.headers or "cf-ray" in request.headers
    path = request.url.path

    if host in LOCAL_HOSTS and not via_cloudflare:
        return await call_next(request)
    if host == MCP_HOST:
        if path == "/mcp" or path.startswith("/mcp/"):
            if not _bearer_ok(request):
                return _unauthorized()
            return await _call_as(request, call_next)
        if path.startswith(MCP_OPEN_PATHS):
            return await call_next(request)
        return PlainTextResponse("Not found", status_code=404)
    if host == BOARD_HOST:
        token = request.headers.get("cf-access-jwt-assertion") or request.cookies.get("CF_Authorization")
        if not token:
            return _forbidden("no Access token", request)
        try:
            request.state.user = verify_access_jwt(token)
        except (jwt.PyJWTError, ValueError) as e:
            return _forbidden(str(e), request)
        if path.startswith(OWNER_ONLY_PATHS) and request.state.user != _config()[2]:
            return _forbidden(f"{request.state.user} is not the owner", request)
        return await _call_as(request, call_next)
    return _forbidden("unknown host", request)
