"""GitHub push webhooks pointing at Watson (`/hooks/github` on the MCP host).

One org webhook covers every repo in that org, new repos included; a repo under
a personal account gets its own repo webhook. Watson adds them with my gh
login (org hooks need the `admin:org_hook` scope) the first time it syncs a
GitHub repo, and records the result in `sources.config["webhook"]` ("org" or
"repo"), so the scheduler polls covered repos only hourly. On failure it keeps
polling as before and retries a day later. Watson never deletes hooks.
Enabled by `WATSON_GITHUB_WEBHOOK_SECRET`.
"""
import json
import logging
import os
import subprocess
from datetime import UTC, datetime, timedelta

log = logging.getLogger(__name__)

URL = os.environ.get("WATSON_MCP_URL", "https://watson-mcp.awade.sh").rstrip("/") + "/hooks/github"
RETRY = timedelta(days=1)


def secret() -> str | None:
    return os.environ.get("WATSON_GITHUB_WEBHOOK_SECRET") or None


def _gh(*args: str, body: dict | None = None):
    proc = subprocess.run(["gh", "api", *args, *(["--input", "-"] if body else [])],
                          input=json.dumps(body) if body else None, capture_output=True, text=True, timeout=60)
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[-300:])
    return json.loads(proc.stdout or "null")


def ensure(owner: str, repo: str) -> str:
    """Make sure pushes from owner/repo reach Watson. Returns "org" or "repo"."""
    kind = "org" if _gh(f"users/{owner}")["type"] == "Organization" else "repo"
    path = f"orgs/{owner}" if kind == "org" else f"repos/{owner}/{repo}"
    hooks = _gh(f"{path}/hooks?per_page=100")
    if not any((h.get("config") or {}).get("url") == URL for h in hooks):
        _gh(f"{path}/hooks", "--method", "POST", body={
            "name": "web", "active": True, "events": ["push"],
            "config": {"url": URL, "content_type": "json", "secret": secret(), "insecure_ssl": "0"}})
        log.info("added a GitHub %s webhook on %s", kind, path)
    return kind


def config_for(source: dict) -> dict | None:
    """Updated source config after making sure a webhook covers this GitHub repo,
    or None when there's nothing to do (not GitHub, disabled, done, or retried recently)."""
    host, _, path = source["locator"].partition("/")
    cfg = source["config"]
    if host != "github.com" or not secret() or cfg.get("webhook"):
        return None
    tried = cfg.get("webhook_tried_at")
    if tried and datetime.fromisoformat(tried.replace("Z", "+00:00")) > datetime.now(UTC) - RETRY:
        return None
    owner, repo = path.split("/", 1)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        return {**cfg, "webhook": ensure(owner, repo), "webhook_tried_at": now, "webhook_error": None}
    except Exception as e:  # keep polling; the error shows in the source's config
        log.warning("webhook for %s not set up: %s", source["locator"], e)
        return {**cfg, "webhook_tried_at": now, "webhook_error": str(e)[:300]}


def covered(source: dict) -> bool:
    return bool(secret() and source["kind"] == "git" and source["config"].get("webhook"))
