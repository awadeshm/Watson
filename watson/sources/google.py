"""Google accounts as a source of meeting notes (Gmail + Drive, read-only).

Each connected Google account is a `sources` row (kind 'google', locator = the
email, no project). Connecting is a normal OAuth web sign-in from the board
(`/google/connect` -> Google -> `/oauth/google/callback`), using the "Watson"
web client of the email-eddie Cloud project (published, unverified; Google
shows its "unverified app" screen once). Scopes: gmail.readonly, drive.readonly.

Secrets live in the macOS Keychain, read and written with /usr/bin/security
(items it creates are readable by it without a GUI prompt, which matters for
the headless service):
  watson-google-client-secret      the OAuth client secret (I stored it)
  watson-google-<email>            each account's refresh token

check() (every scheduler pass) looks for new
  - Gemini notes docs: Google Docs named "... Notes by Gemini" (owned or shared)
  - meeting-notes emails: the Gemini notes email, and subjects like notes /
    minutes / MoM / recap / action items / meeting summary (incl. forwards)
and hands them to watson.sources.meetings.ingest. It never creates tasks
itself, so it always returns None (no snapshot); meetings.process_pending
does the rest in the same pass. Re-sending is a no-op (external ids).
"""
import base64
import html
import json
import logging
import os
import re
import secrets
import subprocess
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr
from urllib.parse import urlencode

import httpx

from watson import config
from watson.core import SourceBusy, WatsonError, activity, projects, users
from watson.db import now, transaction
from watson.sources import meetings
from watson.sources.base import SourceAdapter

log = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL = "https://www.googleapis.com/auth/gmail.readonly"
DRIVE = "https://www.googleapis.com/auth/drive.readonly"
CALENDAR = "https://www.googleapis.com/auth/calendar.readonly"
SCOPES = ["openid", "email", GMAIL, DRIVE, CALENDAR]
REQUIRED = [GMAIL, DRIVE]  # calendar is optional: without it there's just no "notes missing" check
REDIRECT = f"{config.BOARD_URL}/oauth/google/callback"
LOOKBACK = timedelta(days=int(os.environ.get("WATSON_GOOGLE_LOOKBACK_DAYS", "14")))
OVERLAP = timedelta(hours=2)          # each pass re-reads a little; ingest ignores repeats
# The Gemini notes email always; otherwise meeting-ish subjects outside the
# promotions / social / updates / forums tabs (keeps release notes, newsletters out).
GMAIL_QUERY = ('{from:gemini-notes@google.com (subject:("meeting notes" OR "call notes" OR "notes from" OR '
               'minutes OR MoM OR recap OR "meeting summary" OR "action items" OR "next steps" OR "follow up" OR '
               '"follow-up") -category:promotions -category:social -category:updates -category:forums)} '
               '-in:chats -in:spam -in:trash')
MAX_MESSAGES = 50
_STATES: dict[str, datetime] = {}     # OAuth state -> issued at (single-use, 15 min)


# -- keychain ------------------------------------------------------------------

def _keychain_get(service: str) -> str | None:
    p = subprocess.run(["/usr/bin/security", "find-generic-password", "-a", "watson", "-s", service, "-w"],
                       capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 and p.stdout.strip() else None


def _keychain_set(service: str, value: str) -> None:
    # `security -i` reads the command from stdin, so the token never appears in argv / ps.
    cmd = f'add-generic-password -U -a watson -s "{service}" -w "{value}"\n'
    p = subprocess.run(["/usr/bin/security", "-i"], input=cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise WatsonError(f"Keychain write failed: {p.stderr.strip()[:200]}")


def _client() -> tuple[str, str]:
    cid = os.environ.get("WATSON_GOOGLE_CLIENT_ID", "").strip()
    secret = _keychain_get("watson-google-client-secret")
    if not cid or not secret:
        raise WatsonError("Google client isn't configured (WATSON_GOOGLE_CLIENT_ID / Keychain secret)")
    return cid, secret


# -- connect (OAuth web flow) ----------------------------------------------------

def auth_url(login_hint: str | None = None) -> str:
    cid, _ = _client()
    state = secrets.token_urlsafe(24)
    _STATES[state] = datetime.now(UTC)
    for s, t in list(_STATES.items()):
        if datetime.now(UTC) - t > timedelta(minutes=15):
            _STATES.pop(s, None)
    params = {"client_id": cid, "redirect_uri": REDIRECT, "response_type": "code", "scope": " ".join(SCOPES),
              "access_type": "offline", "prompt": "consent select_account", "state": state}
    if login_hint:
        params["login_hint"] = login_hint
    return f"{AUTH_URL}?{urlencode(params)}"


def _id_email(id_token: str) -> str:
    payload = id_token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return claims["email"].lower()


def finish_connect(conn, actor, code: str, state: str) -> dict:
    issued = _STATES.pop(state or "", None)
    if not issued or datetime.now(UTC) - issued > timedelta(minutes=15):
        raise WatsonError("This sign-in link expired; start again from the board")
    cid, secret = _client()
    r = httpx.post(TOKEN_URL, data={"code": code, "client_id": cid, "client_secret": secret,
                                    "redirect_uri": REDIRECT, "grant_type": "authorization_code"}, timeout=20)
    if r.status_code != 200:
        raise WatsonError(f"Google refused the sign-in: {r.text[:200]}")
    tok = r.json()
    granted = set(tok.get("scope", "").split())
    missing = [s for s in REQUIRED if s not in granted]
    if missing:
        raise WatsonError("Google didn't grant: " + ", ".join(s.rsplit("/", 1)[1] for s in missing)
                          + ". Tick both boxes on Google's consent screen.")
    if not tok.get("refresh_token"):
        raise WatsonError("Google returned no refresh token; disconnect Watson in your Google account and retry")
    email = _id_email(tok["id_token"])
    _keychain_set(f"watson-google-{email}", tok["refresh_token"])
    existing = conn.execute("SELECT id FROM sources WHERE kind = 'google' AND locator = ?", (email,)).fetchone()
    with transaction(conn):
        if existing:
            conn.execute("UPDATE sources SET enabled = 1, last_error = NULL WHERE id = ?", (existing["id"],))
            sid = existing["id"]
        else:
            sid = conn.execute("INSERT INTO sources (kind, locator, name, project_id, config, created_at, owner)"
                               " VALUES ('google', ?, ?, NULL, ?, ?, ?)",
                               (email, email, json.dumps({}), now(), users.acting_user() or None)).lastrowid
        activity.log(conn, actor, "source", sid, "connect", {"google": [None, email]})
    src = projects.get_source(conn, sid)
    projects.update_source(conn, sid, config={**src["config"], "scopes": sorted(granted & set(SCOPES[2:]))})
    return projects.get_source(conn, sid)


def disconnect(conn, actor, source_id: int) -> None:
    src = projects.get_source(conn, source_id)
    if src["kind"] != "google":
        raise WatsonError("Not a Google account")
    token = _keychain_get(f"watson-google-{src['locator']}")
    if token:  # tell Google too; ignore failures (the local switch-off is what matters)
        try:
            httpx.post("https://oauth2.googleapis.com/revoke", data={"token": token}, timeout=10)
        except httpx.HTTPError:
            pass
    subprocess.run(["/usr/bin/security", "delete-generic-password", "-a", "watson", "-s",
                    f"watson-google-{src['locator']}"], capture_output=True)
    projects.update_source(conn, source_id, enabled=0)
    with transaction(conn):
        activity.log(conn, actor, "source", source_id, "disconnect", {"google": [src["locator"], None]})


# -- API access -------------------------------------------------------------------

class GoogleSession:
    def __init__(self, email: str):
        self.email = email
        refresh = _keychain_get(f"watson-google-{email}")
        if not refresh:
            raise WatsonError(f"{email} isn't connected (no token); connect it again on the Meetings page")
        cid, secret = _client()
        r = httpx.post(TOKEN_URL, data={"client_id": cid, "client_secret": secret, "refresh_token": refresh,
                                        "grant_type": "refresh_token"}, timeout=20)
        if r.status_code != 200:
            raise WatsonError(f"Google sign-in for {email} stopped working ({r.json().get('error', r.status_code)});"
                              " connect it again on the Meetings page")
        self.http = httpx.Client(headers={"Authorization": f"Bearer {r.json()['access_token']}"}, timeout=30)

    def get(self, url: str, **params) -> httpx.Response:
        r = self.http.get(url, params=params)
        if r.status_code == 429 or (r.status_code == 403 and any(
                k in r.text for k in ("Quota exceeded", "rateLimitExceeded", "userRateLimitExceeded"))):
            raise SourceBusy(f"Google API quota reached for {url.split('/v')[0]} (shared per user across"
                             " the Cloud project's apps); retrying on the next pass")
        if r.status_code >= 400:
            raise WatsonError(f"Google API {r.status_code} for {url.split('/v')[0]}: {r.text[:200]}")
        return r


def _rfc3339(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _gemini_docs(g: GoogleSession, since: datetime) -> list[dict]:
    q = ("mimeType = 'application/vnd.google-apps.document' and trashed = false and "
         f"name contains 'Notes by Gemini' and modifiedTime > '{_rfc3339(since)}'")
    files = g.get("https://www.googleapis.com/drive/v3/files", q=q, pageSize=50, orderBy="modifiedTime",
                  fields="files(id,name,createdTime,modifiedTime)", supportsAllDrives="true",
                  includeItemsFromAllDrives="true", corpora="allDrives").json().get("files", [])
    out = []
    for f in files:
        text = g.get(f"https://www.googleapis.com/drive/v3/files/{f['id']}/export", mimeType="text/plain").text
        # "Title – 2026/02/25 11:25 GMT+08:00 – Notes by Gemini" (en dashes) -> "Title"
        title = re.sub(r"\s*[-–—]\s*Notes by Gemini\s*$", "", f["name"])
        title = re.sub(r"\s*[-–—]\s*\d{4}/\d{2}/\d{2}\s+\d{1,2}:\d{2}.*$", "", title).strip()
        out.append({"channel": "gemini", "external_id": f"gdoc:{f['id']}", "title": title,
                    "started_at": f["createdTime"], "content": text})
    return out


def _body(payload: dict) -> str:
    """Plain text of a Gmail message: prefer text/plain parts, else stripped HTML."""
    plain, htmls = [], []

    def walk(p):
        mime, data = p.get("mimeType", ""), p.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(base64.urlsafe_b64decode(data).decode("utf-8", "replace"))
        elif data and mime == "text/html":
            htmls.append(base64.urlsafe_b64decode(data).decode("utf-8", "replace"))
        for c in p.get("parts", []) or []:
            walk(c)
    walk(payload)
    if plain:
        return "\n".join(plain)
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", "\n".join(htmls))
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", text)
    return html.unescape(re.sub(r"<[^>]+>", " ", text))


DOC_LINK = re.compile(r"docs\.google\.com/document/d/([A-Za-z0-9_-]{20,})")


def _raw_parts(payload: dict) -> str:
    """All text/html parts decoded, for finding links the plain-text part drops."""
    out = []

    def walk(p):
        data = p.get("body", {}).get("data")
        if data and p.get("mimeType", "").startswith("text/"):
            out.append(base64.urlsafe_b64decode(data).decode("utf-8", "replace"))
        for c in p.get("parts", []) or []:
            walk(c)
    walk(payload)
    return "\n".join(out)


def _meeting_emails(g: GoogleSession, since: datetime, have_docs: set[str]) -> list[dict]:
    """One note per thread (its latest message quotes the earlier ones). A Gemini
    notes email whose doc Watson already has is skipped (same notes twice)."""
    q = f"{GMAIL_QUERY} after:{int(since.timestamp())}"
    msgs = g.get("https://gmail.googleapis.com/gmail/v1/users/me/messages", q=q,
                 maxResults=MAX_MESSAGES).json().get("messages", [])
    latest: dict[str, dict] = {}
    for m in msgs:  # newest first: keep the first message seen per thread
        latest.setdefault(m["threadId"], m)
    out = []
    for m in latest.values():
        full = g.get(f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{m['id']}", format="full").json()
        headers = {h["name"].lower(): h["value"] for h in full["payload"].get("headers", [])}
        sender = parseaddr(headers.get("from", ""))[1].lower()
        body = _body(full["payload"]).strip()
        if sender == "gemini-notes@google.com" and any(
                d in have_docs for d in DOC_LINK.findall(_raw_parts(full["payload"]))):
            continue
        content = f"Subject: {headers.get('subject', '')}\nFrom: {headers.get('from', '')}\nDate: {headers.get('date', '')}\n\n" + body
        out.append({"channel": "gemini" if sender == "gemini-notes@google.com" else "email",
                    # thread + latest message: a new reply re-sends the thread once
                    "external_id": f"gmail:{m['threadId']}:{m['id']}",
                    "title": headers.get("subject", ""), "sender": sender,
                    "started_at": datetime.fromtimestamp(int(full["internalDate"]) / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "content": content})
    return out


def _calendar_events(g: GoogleSession, since: datetime) -> list[dict]:
    """My primary calendar from `since` to the end of tomorrow (single events)."""
    until = datetime.now(UTC) + timedelta(days=2)
    events, token = [], None
    while True:
        page = g.get("https://www.googleapis.com/calendar/v3/calendars/primary/events",
                     timeMin=_rfc3339(since), timeMax=_rfc3339(until), singleEvents="true", orderBy="startTime",
                     maxResults=250, **({"pageToken": token} if token else {})).json()
        events += page.get("items", [])
        token = page.get("nextPageToken")
        if not token or len(events) > 2000:
            return events


class GoogleAdapter(SourceAdapter):
    kind = "google"

    def check(self, conn, source: dict, force: bool = False):
        state = source["state"]
        last = state.get("checked_through")
        since = (datetime.fromisoformat(last.replace("Z", "+00:00")) - OVERLAP) if last and not force \
            else datetime.now(UTC) - LOOKBACK
        started = datetime.now(UTC)
        g = GoogleSession(source["locator"])
        docs = _gemini_docs(g, since)
        have = {r["external_id"][5:] for r in conn.execute(
            "SELECT external_id FROM meeting_notes WHERE external_id LIKE 'gdoc:%'")} | {d["external_id"][5:] for d in docs}
        found = docs + _meeting_emails(g, since, have)
        new = 0
        for n in found:
            if len(n["content"].strip()) < 20:
                continue
            try:
                note = meetings.ingest(conn, n["channel"], n["content"], title=n["title"], started_at=n["started_at"],
                                       sender=n.get("sender"), account=source["locator"], external_id=n["external_id"],
                                       user=source.get("owner"))
                new += 0 if note["duplicate"] else 1
            except WatsonError as e:
                log.warning("google %s: skipped %s: %s", source["locator"], n["external_id"], e)
        from watson.sources import emailtasks
        n_threads = emailtasks.collect(conn, g, source)  # if email tasks are on for this account
        source = projects.get_source(conn, source["id"])
        state = source["state"]
        n_events = None
        if CALENDAR in source["config"].get("scopes", []):
            from watson.sources import calendar
            # Events can be added/moved after the fact: always re-read the last 14 days.
            n_events = calendar.upsert(conn, source["id"], source["locator"],
                                       _calendar_events(g, datetime.now(UTC) - LOOKBACK))
        projects.update_source(conn, source["id"], state={**state, "checked_through": _rfc3339(started),
                                                           "last_found": len(found), "last_new": new,
                                                           "calendar_events": n_events, "email_threads_new": n_threads})
        if new:
            log.info("google %s: %d new meeting notes (of %d found)", source["locator"], new, len(found))
        return None  # notes go to the meeting pipeline; nothing to reconcile here

    def extract(self, conn, source, snapshot, run_id):  # never called: check() returns None
        return []

    def resolve_review(self, conn, actor, review, decision):
        raise WatsonError("Google sources have no reviews")
