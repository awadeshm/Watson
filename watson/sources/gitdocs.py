"""Docs from git repos: the docs/ folder in the watson-docs format (skills/watson-docs).

Runs inside the git source's check() (sources/git.py), right after the fetch, for
repos with docs switched on (`sources.config.docs`, project page → Repos & sheets),
whatever happens with tasks. Default branch only, no AI:

- Files: `docs/**/*.md` (or `dev-docs/**/*.md` when the repo keeps public site
  content in docs/ and has dev-docs/README.md), the root README.md (the project's
  front page), and the files `docs/README.md` lists under `include` (globs).
- Cheap check: a hash of those files' blob ids (`state.docs_hash`); unchanged ->
  nothing read. Otherwise only files whose blob changed are read.
- Each file: frontmatter -> title, type, summary, tags, status, updated; the body
  without its leading `# title` heading. No frontmatter: the first `# heading` (else
  the file name) is the title.
- Written with core.docs.apply_source_docs in one transaction; files gone from the
  repo leave Watson.
"""
import fnmatch
import hashlib
import json
import logging
import re

from watson.core import docs
from watson.core.projects import GITLAB_HOSTS, update_source
from watson.sources import tasksmd

log = logging.getLogger(__name__)
MAX_DOC_BYTES = 400_000
MAX_DOCS = 500


def doc_files(listing: dict[str, str]) -> tuple[str, list[str]]:
    """listing: path -> blob of every file at the revision. -> (docs root, the files to read)."""
    root = "dev-docs/" if "dev-docs/README.md" in listing else "docs/"
    files = [p for p in listing if p.startswith(root) and p.lower().endswith((".md", ".markdown"))]
    readme = next((p for p in listing if p.lower() == "readme.md"), None)
    if readme:
        files.append(readme)
    return root, files


_FM = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(\n|\Z)", re.S)


def frontmatter(text: str) -> tuple[dict, str]:
    """-> (frontmatter, body). YAML, or, when the YAML doesn't parse (an unquoted
    "summary: a: b" is common), line by line: `key: value` (value = everything after
    the first colon) and `  - item` lists."""
    fm, body, _ = tasksmd.split_frontmatter(text)
    m = _FM.match(text)
    if fm or not m:
        return fm, body
    out, key = {}, None
    for line in m.group(1).splitlines():
        item = re.match(r"\s+-\s+(.*)", line)
        if item and key:
            out[key] = (out[key] if isinstance(out[key], list) else []) + [item.group(1).strip()]
            continue
        kv = re.match(r"([A-Za-z][\w-]*):\s*(.*)", line)
        if kv:
            key = kv.group(1).lower()
            out[key] = kv.group(2).strip().strip("'\"")
    return out, text[m.end():]


def include_globs(index_text: str) -> list[str]:
    """`include:` entries of the docs index: 'path/glob' or 'path/glob: note'."""
    fm, _ = frontmatter(index_text)
    out = []
    for entry in fm.get("include") or []:
        if isinstance(entry, dict):
            out.extend(str(k) for k in entry)
        elif isinstance(entry, str):
            out.append(entry.split(":", 1)[0].strip())
    return [g.strip().lstrip("./") for g in out if g.strip()]


def parse(path: str, text: str) -> dict:
    """A doc file -> title, type, summary, tags, status, updated_on, body."""
    from watson.core.tasks import normalize_tags
    fm, body = frontmatter(text.replace("\r\n", "\n"))
    title = str(fm.get("title") or "").strip()
    m = re.match(r"\s*#\s+(.+?)\s*#*\s*\n", body + "\n")
    if m and (not title or m.group(1).strip().lower() == title.lower()):
        title = title or m.group(1).strip()
        body = body[m.end():]
    if not title:
        name = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        title = (path.rsplit("/", 2)[-2] if name.lower() == "readme" and "/" in path else name)
        title = re.sub(r"[-_]+", " ", title).strip().capitalize() or path
    typ = str(fm.get("type") or "").strip().lower() or None
    status = str(fm.get("status") or "current").strip().lower()
    updated = fm.get("updated")
    return {"title": title[:200], "type": typ if typ in docs.TYPES else ("notes" if typ else None),
            "summary": " ".join(str(fm.get("summary") or "").split())[:300],
            "tags": normalize_tags(fm.get("tags")), "status": status if status in docs.STATUSES else "current",
            "updated_on": str(updated)[:10] if updated else None, "body": body.strip("\n") + "\n"}


def sync(conn, source: dict, repo, rev: str, branch: str, git, force: bool = False) -> dict | None:
    """Bring the repo's pages in Watson up to date with `rev`. git: sources.git._git.
    -> counts, or None when nothing changed."""
    listing = {}
    for line in git("ls-tree", "-r", rev, cwd=repo).splitlines():
        meta, path = line.split("\t", 1)
        parts = meta.split()
        if parts[1] == "blob":
            listing[path] = parts[2]
    root, files = doc_files(listing)
    index = root + "README.md"
    if index in listing:
        globs = include_globs(git("show", f"{rev}:{index}", cwd=repo))
        files += [p for p in listing if p.lower().endswith((".md", ".markdown"))
                  and any(fnmatch.fnmatch(p, g) for g in globs)]
    files = sorted(dict.fromkeys(files))[:MAX_DOCS]
    blobs = {p: listing[p] for p in files}
    docs_hash = hashlib.sha256(json.dumps(sorted(blobs.items())).encode()).hexdigest()
    if not force and docs_hash == source["state"].get("docs_hash"):
        return None
    have = docs.source_blobs(conn, source["id"])
    host = source["locator"].split("/", 1)[0]
    blob_path = "/-/blob/" if host in GITLAB_HOSTS else "/blob/"
    changed = []
    for path, blob in blobs.items():
        if not force and have.get(path) == blob:
            continue
        text = git("show", f"{rev}:{path}", cwd=repo)[:MAX_DOC_BYTES]
        changed.append({**parse(path, text), "path": path, "blob": blob,
                        "url": f"https://{source['locator']}{blob_path}{branch}/{path}"})
    counts = docs.apply_source_docs(conn, source, changed, set(blobs))
    update_source(conn, source["id"], state={**source["state"], "docs_hash": docs_hash, "docs_root": root})
    log.info("docs %s: %s", source["name"], counts)
    return counts
