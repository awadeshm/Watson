"""Project website + logo.

URL, in order of trust:
  1. set by me (board, chat, CLI): never changed by Watson;
  2. `url:` / `website:` in a repo's TASKS.md frontmatter;
  3. one AI call (at most weekly per project) that must pick from URLs that
     actually appear in the repos (README, package.json, site configs, CNAME...),
     or answer none. The site must load before it's saved.
Logo: the site's apple-touch-icon or best favicon, saved in data/icons/ and
served by the board at /icons/<file>.
"""
import hashlib
import logging
import re
import ssl
import urllib.request
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import certifi

from watson import ai, config
from watson.core import WatsonError, projects
from watson.db import now
from watson.model import watson
from watson.sources import tasksmd
from watson.sources.git import GitAdapter, _git

log = logging.getLogger(__name__)

ICON_DIR = config.DATA_DIR / "icons"
RECHECK = timedelta(days=7)
UA = "Mozilla/5.0 (Macintosh) Watson/1.0 (+https://watson.awade.sh)"
MAX_HTML, MAX_ICON = 1_000_000, 300_000
_CTX = ssl.create_default_context(cafile=certifi.where())

URL_RE = re.compile(r"https?://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?::\d+)?(?:/[^\s)\"'<>`\]\\,]*)?")
EVIDENCE = re.compile(r"(?i)(^|/)(readme[^/]*\.md|package\.json|cname|app\.json|manifest\.json|site\.webmanifest"
                      r"|(next|nuxt|astro|docusaurus|vite|svelte)\.config\.[cm]?[jt]s|_config\.ya?ml|hugo\.toml"
                      r"|wrangler\.toml|vercel\.json|netlify\.toml|firebase\.json|index\.html|layout\.[jt]sx?"
                      r"|tasks\.md|info\.plist|appsscript\.json)$")
NOISE = re.compile(r"(?i)(^|\.)(github\.com|gitlab\.com|githubusercontent\.com|shields\.io|npmjs\.(com|org)"
                   r"|tailwindcss\.com|nextjs\.org|reactjs\.org|react\.dev|reactnative\.dev|babeljs\.io|swc\.rs"
                   r"|vitejs\.dev|vercel\.com|netlify\.com|cocoapods\.org|w3\.org|schema\.org|example\.(com|org)"
                   r"|googleapis\.com|gstatic\.com|google\.com|apple\.com|microsoft\.com|mozilla\.org"
                   r"|stackoverflow\.com|developer\.android\.com|localhost|local\.[\w.-]+|127\.0\.0\.1"
                   r"|claude\.ai|anthropic\.com|openai\.com|stripe\.com|firebase\.google\.com|amazonaws\.com"
                   r"|cloudfront\.net|jsdelivr\.net|unpkg\.com|cdnjs\.cloudflare\.com|googletagmanager\.com"
                   r"|google-analytics\.com|expo\.dev|astro\.build|swift\.org|httpbin\.org|github\.io"
                   r"|sentry\.io|rsms\.me|headlessui\.dev|fonts\.\w+\.com)$")
VENDORED = re.compile(r"(?i)(^|/)(node_modules|pods|carthage|vendor|third_party|external|\.build|build|dist"
                      r"|deriveddata|bower_components|\.yarn|packages/[^/]+/node_modules)/")
MAX_FILES_PER_REPO, MAX_CANDIDATES = 12, 40

URL_SCHEMA = {
    "type": "object",
    "properties": {"url": {"type": "string"}, "confidence": {"type": "number"},
                   "reason": {"type": "string"}},
    "required": ["url", "confidence", "reason"],
}


# -- URL discovery -----------------------------------------------------------

def _repo_files(source: dict) -> list[str]:
    repo = GitAdapter().mirror_path(source)
    if not repo.exists():
        return []
    names = _git("ls-tree", "-r", "--name-only", "HEAD", cwd=repo).splitlines()
    picked = [n for n in names if EVIDENCE.search(n) and not VENDORED.search(n)]
    picked.sort(key=lambda n: (n.count("/"), n))  # root files first
    return picked[:MAX_FILES_PER_REPO]


def _read(source: dict, path: str) -> str:
    try:
        return _git("show", f"HEAD:{path}", cwd=GitAdapter().mirror_path(source))[:40_000]
    except WatsonError:
        return ""


def _clean(url: str) -> str:
    return url.rstrip(".;:!?'\"").rstrip("/")


def gather(conn, project: dict) -> tuple[str | None, list[dict]]:
    """-> (URL declared in TASKS.md frontmatter or None, candidate URLs with where they were found)."""
    declared, seen, out = None, set(), []
    for source in projects.list_sources(conn, project_id=project["id"]):
        if source["kind"] != "git":
            continue
        for path in _repo_files(source):
            text = _read(source, path)
            if path.lower().endswith("tasks.md") and "/" not in path:
                fm, _, _ = tasksmd.split_frontmatter(text)
                v = fm.get("url") or fm.get("website")
                if v and not declared:
                    declared = str(v)
            if path.lower().endswith("cname") and text.strip():
                text = "https://" + text.strip().splitlines()[0]
            for i, line in enumerate(text.splitlines(), 1):
                for m in URL_RE.finditer(line):
                    url = _clean(m.group(0))
                    host = urlsplit(url).hostname or ""
                    if NOISE.search(host):
                        continue
                    labels = host.split(".")
                    apex = ".".join(labels[-2:]) if len(labels) > 2 and len(labels[-2]) > 3 else None
                    for u in dict.fromkeys([url, f"https://{host}"] + ([f"https://{apex}"] if apex else [])):
                        if u not in seen and len(out) < MAX_CANDIDATES:
                            seen.add(u)
                            out.append({"url": u, "where": f"{source['name']}:{path}:{i}",
                                        "line": line.strip()[:160]})
    return declared, out


def choose_url(project: dict, candidates: list[dict]) -> str | None:
    if not candidates:
        return None
    listing = "\n".join(f"- {c['url']}    ({c['where']}: {c['line']})" for c in candidates)
    prompt = (f"Project: {project['name']} ({projects.PROJECT_TYPES.get(project['type'], project['type'])}).\n"
              f"Context: {project['context'] or '-'}\n\nURLs found in its repositories:\n{listing}\n\n"
              "Which one is this product's main public website (its homepage, where a customer would go)? "
              "Prefer the bare homepage over deep links, docs or API endpoints. Ignore staging/dev hosts, "
              "APIs, third-party tools and libraries. Answer with a URL copied exactly from the list, "
              "or an empty string if none is clearly the product's site.")
    try:
        r = ai.ask_json(prompt, URL_SCHEMA, timeout=180)
    except ai.AIError as e:
        log.warning("URL discovery AI failed for %s: %s", project["name"], e)
        return None
    url = (r.get("url") or "").strip()
    if url not in {c["url"] for c in candidates} or r.get("confidence", 0) < 0.6:
        return None
    return url


def _get(url: str, limit: int) -> tuple[bytes, str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=12, context=_CTX) as r:
        return r.read(limit + 1), r.headers.get_content_type(), r.geturl()


def reachable(url: str) -> bool:
    try:
        _get(url, 2048)
        return True
    except Exception:
        return False


# -- logo --------------------------------------------------------------------

class _Icons(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        rel = (a.get("rel") or "").lower()
        if tag == "link" and "icon" in rel and a.get("href"):
            sizes = [int(n) for n in re.findall(r"(\d+)x\d+", a.get("sizes") or "")]
            self.links.append({"href": a["href"], "apple": "apple-touch-icon" in rel,
                               "size": max(sizes) if sizes else 0, "type": (a.get("type") or "").lower(),
                               "svg": (a.get("type") or "").endswith("svg") or a["href"].lower().endswith(".svg")})


def _rank(link: dict) -> tuple:
    # apple-touch-icon (180px, opaque) > large PNG > SVG > small favicons
    return (link["apple"], link["size"] >= 64, link["svg"], link["size"])


_MAGIC = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpg", b"GIF8": "gif", b"\x00\x00\x01\x00": "ico", b"RIFF": "webp"}


def _kind(data: bytes, ctype: str) -> str | None:
    for magic, ext in _MAGIC.items():
        if data.startswith(magic):
            return ext
    if ctype == "image/svg+xml" or data.lstrip()[:200].lower().startswith((b"<svg", b"<?xml")):
        return "svg" if b"<svg" in data[:2000].lower() else None
    return None


APP_STORE = re.compile(r"apps\.apple\.com/(?:([a-z]{2})/)?app/(?:[^/]+/)?id(\d+)", re.I)


def _app_store_icon(url: str) -> tuple[bytes, str] | None:
    """App Store links: the app's own icon via Apple's public lookup API (the
    page's favicon would be Apple's logo)."""
    m = APP_STORE.search(url)
    if not m:
        return None
    import json
    data, _, _ = _get(f"https://itunes.apple.com/lookup?id={m[2]}&country={(m[1] or 'us').lower()}", 200_000)
    results = json.loads(data or b"{}").get("results") or []
    art = results and (results[0].get("artworkUrl512") or results[0].get("artworkUrl100"))
    if not art:
        return None
    img, ctype, _ = _get(art, MAX_ICON)
    ext = _kind(img, ctype)
    return (img, ext) if ext and len(img) <= MAX_ICON else None


def fetch_icon(url: str) -> tuple[bytes, str] | None:
    """Best logo for a site -> (bytes, extension), or None."""
    if APP_STORE.search(url):
        return _app_store_icon(url)
    html, ctype, final = _get(url, MAX_HTML)
    parser = _Icons()
    if ctype == "text/html":
        parser.feed(html[:MAX_HTML].decode("utf-8", "replace"))
    tries = [urljoin(final, l["href"]) for l in sorted(parser.links, key=_rank, reverse=True)]
    tries.append(urljoin(final, "/favicon.ico"))
    for icon_url in dict.fromkeys(tries):
        if not icon_url.startswith(("https://", "http://")):
            continue
        try:
            data, ictype, _ = _get(icon_url, MAX_ICON)
        except Exception:
            continue
        ext = _kind(data, ictype)
        if ext and len(data) <= MAX_ICON:
            return data, ext
    return None


def save_icon(project: dict, data: bytes, ext: str) -> str:
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{project['key'].lower()}-{hashlib.sha1(data).hexdigest()[:8]}.{ext}"
    for old in ICON_DIR.glob(f"{project['key'].lower()}-*"):
        if old.name != name:
            old.unlink()
    (ICON_DIR / name).write_bytes(data)
    return name


# -- refresh -----------------------------------------------------------------

def _stale(ts: str | None) -> bool:
    if not ts:
        return True
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) < datetime.now(UTC) - RECHECK


def refresh(conn, project_ref=None, force: bool = False) -> list[dict]:
    """Find missing URLs (weekly) and logos for active projects. Cheap when nothing is missing."""
    out = []
    targets = ([projects.get_project(conn, project_ref)] if project_ref
               else [p for p in projects.list_projects(conn) if p["key"] != "IN"])
    def need_url(p):
        return not p["url"] and (force or _stale(p["meta_checked_at"]))

    def need_icon(p):
        return bool(p["url"]) and (not p["icon"] or (p["icon"] == "none" and (force or _stale(p["meta_checked_at"]))))

    for p in targets:
        if not (need_url(p) or need_icon(p)):
            continue
        result = {"project": p["name"]}
        try:
            if need_url(p):
                declared, candidates = gather(conn, p)
                url = projects.normalize_url(declared) if declared else choose_url(p, candidates)
                if url and reachable(url):
                    projects.update_project(conn, watson("meta"), p["id"], url=url)
                    result["url"] = url
                projects.set_meta(conn, p["id"], meta_checked_at=now())
                p = projects.get_project(conn, p["id"])
            if need_icon(p):
                icon = fetch_icon(p["url"])
                name = save_icon(p, *icon) if icon else "none"
                projects.set_meta(conn, p["id"], icon=name, meta_checked_at=now())
                result["icon"] = name
        except Exception as e:  # never break the scheduler over a logo
            log.warning("project meta for %s failed: %s", p["name"], e)
            projects.set_meta(conn, p["id"], meta_checked_at=now())
            result["error"] = str(e)[:200]
        if len(result) > 1:
            out.append(result)
    return out


def icon_path(name: str) -> Path | None:
    if not re.fullmatch(r"[a-z0-9]+-[0-9a-f]{8}\.(png|jpg|gif|ico|webp|svg)", name or ""):
        return None
    path = ICON_DIR / name
    return path if path.exists() else None
