"""OAuth 2.1 authorization server for the remote MCP connector.

claude.ai registers itself (dynamic client registration), sends me to the
consent page on the board host (behind Cloudflare Access, so only I can
approve), then swaps the code for tokens using PKCE (S256). Codes and tokens are
random strings; only their SHA-256 hashes are stored. Refresh tokens rotate; a
reused refresh token revokes its whole grant.
"""
import base64
import hashlib
import json
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from watson.core import WatsonError, activity
from watson.db import now, transaction
from watson.model import Actor

CODE_TTL = timedelta(minutes=5)
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=30)

# Where claude.ai (web, desktop, mobile) and local MCP clients send me back to.
ALLOWED_REDIRECT_HOSTS = {"claude.ai", "claude.com"}
LOCAL_REDIRECT_HOSTS = {"localhost", "127.0.0.1"}


class OAuthError(WatsonError):
    """An OAuth protocol error: `error` is the RFC 6749 code."""

    def __init__(self, error: str, description: str = ""):
        super().__init__(description or error)
        self.error, self.description = error, description


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _at(delta: timedelta) -> str:
    return (datetime.now(UTC) + delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def redirect_allowed(uri: str) -> bool:
    try:
        u = urlsplit(uri)
    except ValueError:
        return False
    if u.fragment:
        return False
    if u.scheme == "https" and u.hostname in ALLOWED_REDIRECT_HOSTS:
        return True
    return u.scheme == "http" and u.hostname in LOCAL_REDIRECT_HOSTS


# -- clients -----------------------------------------------------------------

def register_client(conn: sqlite3.Connection, redirect_uris: list[str], client_name: str = "") -> dict:
    if not redirect_uris or not isinstance(redirect_uris, list):
        raise OAuthError("invalid_redirect_uri", "redirect_uris is required")
    bad = [u for u in redirect_uris if not isinstance(u, str) or not redirect_allowed(u)]
    if bad:
        raise OAuthError("invalid_redirect_uri", f"redirect URI not allowed: {bad[0]}")
    client_id = "wc_" + secrets.token_urlsafe(18)
    with transaction(conn):
        conn.execute("INSERT INTO oauth_clients (client_id, client_name, redirect_uris, created_at)"
                     " VALUES (?,?,?,?)", (client_id, (client_name or "")[:100], json.dumps(redirect_uris), now()))
    return get_client(conn, client_id)


def get_client(conn: sqlite3.Connection, client_id: str) -> dict:
    row = conn.execute("SELECT * FROM oauth_clients WHERE client_id = ?", (client_id or "",)).fetchone()
    if not row:
        raise OAuthError("invalid_client", "unknown client")
    return {**dict(row), "redirect_uris": json.loads(row["redirect_uris"])}


def check_authorize(conn: sqlite3.Connection, params: dict) -> dict:
    """Validate an /authorize request. Errors here must NOT redirect (bad client or URI)."""
    client = get_client(conn, params.get("client_id"))
    if params.get("redirect_uri") not in client["redirect_uris"]:
        raise OAuthError("invalid_request", "redirect_uri doesn't match the registered one")
    return client


def check_authorize_params(params: dict) -> None:
    """Errors here are reported back to the client via redirect."""
    if params.get("response_type") != "code":
        raise OAuthError("unsupported_response_type", "only response_type=code")
    if not params.get("code_challenge") or params.get("code_challenge_method") != "S256":
        raise OAuthError("invalid_request", "PKCE with S256 is required")


def create_code(conn: sqlite3.Connection, actor: Actor, params: dict, email: str) -> str:
    client = check_authorize(conn, params)
    check_authorize_params(params)
    code = secrets.token_urlsafe(32)
    with transaction(conn):
        conn.execute(
            "INSERT INTO oauth_codes (code_hash, client_id, redirect_uri, code_challenge, scope, resource,"
            " email, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (_hash(code), client["client_id"], params["redirect_uri"], params["code_challenge"],
             params.get("scope") or "", params.get("resource"), email, now(), _at(CODE_TTL)))
        activity.log(conn, actor, "oauth_client", 0, "authorize",
                     {"client": client["client_name"] or client["client_id"], "email": email})
    return code


# -- tokens ------------------------------------------------------------------

def _issue(conn, client_id: str, email: str, scope: str, family: str) -> dict:
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(40)
    ts = now()
    for token, kind, ttl in ((access, "access", ACCESS_TTL), (refresh, "refresh", REFRESH_TTL)):
        conn.execute("INSERT INTO oauth_tokens (token_hash, kind, family, client_id, email, scope,"
                     " created_at, expires_at) VALUES (?,?,?,?,?,?,?,?)",
                     (_hash(token), kind, family, client_id, email, scope, ts, _at(ttl)))
    conn.execute("UPDATE oauth_clients SET last_used_at = ? WHERE client_id = ?", (ts, client_id))
    out = {"access_token": access, "token_type": "Bearer", "expires_in": int(ACCESS_TTL.total_seconds()),
           "refresh_token": refresh}
    if scope:
        out["scope"] = scope
    return out


def _pkce_ok(verifier: str, challenge: str) -> bool:
    if not verifier or not 43 <= len(verifier) <= 128:
        return False
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return secrets.compare_digest(digest, challenge)


def exchange_code(conn: sqlite3.Connection, client_id: str, code: str, redirect_uri: str,
                  code_verifier: str) -> dict:
    get_client(conn, client_id)
    error = None
    with transaction(conn):
        row = conn.execute("SELECT * FROM oauth_codes WHERE code_hash = ?", (_hash(code or ""),)).fetchone()
        if not row or row["client_id"] != client_id:
            error = OAuthError("invalid_grant", "unknown code")
        elif row["used_at"]:
            # A replayed code: revoke whatever it produced (committed before raising).
            conn.execute("UPDATE oauth_tokens SET revoked_at = ? WHERE family = ? AND revoked_at IS NULL",
                         (now(), row["code_hash"]))
            error = OAuthError("invalid_grant", "code already used")
        elif row["expires_at"] < now():
            error = OAuthError("invalid_grant", "code expired")
        elif row["redirect_uri"] != redirect_uri:
            error = OAuthError("invalid_grant", "redirect_uri mismatch")
        elif not _pkce_ok(code_verifier, row["code_challenge"]):
            error = OAuthError("invalid_grant", "PKCE verification failed")
        else:
            conn.execute("UPDATE oauth_codes SET used_at = ? WHERE code_hash = ?", (now(), row["code_hash"]))
            return _issue(conn, client_id, row["email"], row["scope"], family=row["code_hash"])
    raise error


def refresh(conn: sqlite3.Connection, client_id: str, refresh_token: str) -> dict:
    error = None
    with transaction(conn):
        row = conn.execute("SELECT * FROM oauth_tokens WHERE token_hash = ? AND kind = 'refresh'",
                           (_hash(refresh_token or ""),)).fetchone()
        if not row or row["client_id"] != client_id:
            error = OAuthError("invalid_grant", "unknown refresh token")
        elif row["revoked_at"]:
            # Reuse of a rotated token: assume it leaked and end the whole grant.
            conn.execute("UPDATE oauth_tokens SET revoked_at = ? WHERE family = ? AND revoked_at IS NULL",
                         (now(), row["family"]))
            error = OAuthError("invalid_grant", "refresh token was already used")
        elif row["expires_at"] < now():
            error = OAuthError("invalid_grant", "refresh token expired")
        else:
            conn.execute("UPDATE oauth_tokens SET revoked_at = ? WHERE token_hash = ?", (now(), row["token_hash"]))
            return _issue(conn, client_id, row["email"], row["scope"], family=row["family"])
    raise error


def verify_access(conn: sqlite3.Connection, token: str) -> dict | None:
    """The grant behind a bearer token, or None if it isn't a live access token."""
    if not token:
        return None
    row = conn.execute("SELECT * FROM oauth_tokens WHERE token_hash = ? AND kind = 'access'",
                       (_hash(token),)).fetchone()
    if not row or row["revoked_at"] or row["expires_at"] < now():
        return None
    return dict(row)


def list_grants(conn: sqlite3.Connection) -> list[dict]:
    """Connected clients with a live refresh token (for the board / CLI)."""
    rows = conn.execute(
        "SELECT c.client_id, c.client_name, c.created_at, c.last_used_at, t.email,"
        " MAX(t.expires_at) AS expires_at FROM oauth_tokens t JOIN oauth_clients c USING (client_id)"
        " WHERE t.kind = 'refresh' AND t.revoked_at IS NULL AND t.expires_at > ?"
        " GROUP BY c.client_id ORDER BY c.last_used_at DESC", (now(),)).fetchall()
    return [dict(r) for r in rows]


def revoke_client(conn: sqlite3.Connection, actor: Actor, client_id: str) -> int:
    with transaction(conn):
        n = conn.execute("UPDATE oauth_tokens SET revoked_at = ? WHERE client_id = ? AND revoked_at IS NULL",
                         (now(), client_id)).rowcount
        activity.log(conn, actor, "oauth_client", 0, "revoke", {"client_id": client_id, "tokens": n})
    return n
