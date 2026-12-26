"""Docs on the board (a very basic Notion).

- /docs follows the header project picker, the one filter for Today, Inbox, Tasks and
  Docs: all projects, a company, or one project (/docs?project=<slug>; the old
  /docs/p/<slug> redirects). It shows recently edited pages, then the pages.
- /docs/<id>: a page. Pages written in Watson are edited in place (title always
  editable; click the text to edit its Markdown; autosave). Repo pages are read-only.
- The sidebar (Notion-like) holds one search (quick search, ⌘K anywhere) and the page
  trees of the projects in scope.
Every read and write goes through watson.core.docs.
"""
import mimetypes
import subprocess
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from watson.core import WatsonError, activity, docs, projects
from watson.web import markdown, routes
from watson.web.routes import ME, _call, _csrf, _or_404, _scope, get_conn, page

routes.templates.env.filters["snippet"] = markdown.snippet
routes.templates.env.globals["DOC_TYPES"] = docs.TYPES
ACRONYMS = {"api": "API", "apis": "APIs", "ui": "UI", "ios": "iOS", "mcp": "MCP", "ai": "AI", "db": "DB", "ops": "Ops"}


def folder_label(name: str, full: bool = False) -> str:
    """docs/ folder -> heading: 'api' -> 'API', 'addons/gpt-mate' -> 'Gpt mate' (full: 'Addons / Gpt mate')."""
    def one(part: str) -> str:
        words = part.replace("-", " ").replace("_", " ").split()
        return " ".join(ACRONYMS.get(w.lower(), w.capitalize() if i == 0 else w) for i, w in enumerate(words))
    parts = name.split("/")
    return " / ".join(one(p) for p in parts) if full else one(parts[-1])


routes.templates.env.filters["folder_label"] = folder_label

router = APIRouter()
api = APIRouter(prefix="/api", dependencies=[Depends(_csrf)])


def _scope_ids(scope: dict | None) -> list[int] | None:
    if not scope:
        return None
    return list(scope["id"]) if scope.get("company") else [scope["id"]]


def _new_target(scope: dict | None) -> tuple[str, str]:
    """Where + Page puts a page: the picked project, the company's general project, else private."""
    if not scope:
        return "Inbox", "your private pages"
    if scope.get("company"):
        return scope["new_slug"], f"{scope['name']} (general)"
    return scope["slug"], "your private pages" if scope.get("is_inbox") else scope["name"]


def _nav(conn, scope: dict | None, project_id: int | None = None, doc: dict | None = None) -> dict:
    """The docs sidebar: the projects in scope that have pages (plus the current one),
    each with its page tree; the current project open; the current page and its
    parents marked open."""
    counts = docs.counts(conn)
    ids = _scope_ids(scope)
    plist = [p for p in projects.list_projects(conn)
             if (counts.get(p["id"]) and (ids is None or p["id"] in ids)) or p["id"] == project_id]
    plist.sort(key=lambda p: (not p.get("is_inbox"), p["name"].lower()))
    target, target_name = _new_target(scope)
    open_ids = {doc["id"], *(p["id"] for p in doc.get("parents", []))} if doc else set()
    return {"projects": [{**p, "n_docs": counts.get(p["id"], 0), "tree": docs.tree(conn, p["id"]),
                          "open": p["id"] == project_id or len(plist) == 1} for p in plist],
            "project_id": project_id, "doc_id": doc["id"] if doc else None, "open_ids": open_ids,
            "new_target": target, "new_target_name": target_name}


@router.get("/docs", response_class=HTMLResponse)
def docs_home(request: Request, q: str = "", conn=Depends(get_conn)):
    scope = _scope(request, conn)
    ids = _scope_ids(scope)
    project = scope if scope and not scope.get("company") else None
    company = scope if scope and scope.get("company") else None
    nav = _nav(conn, scope, project["id"] if project else None)
    ctx = {"q": q.strip(), "project": project, "company": company, "docnav": nav}
    if ctx["q"]:
        ctx["results"] = docs.search(conn, ctx["q"], project=ids)
    else:
        ctx["recent"] = docs.list_docs(conn, ids, order="recent", limit=8)
        ctx["groups"] = [p for p in nav["projects"] if ids is None or p["id"] in ids]
        counts = docs.counts(conn)
        ctx["no_docs"] = [p for p in projects.list_projects(conn)
                          if not counts.get(p["id"]) and not p.get("is_inbox") and (ids is None or p["id"] in ids)]
    return page(request, conn, "docs", active="docs", **ctx)


@router.get("/docs/p/{ref}", include_in_schema=False)
def project_docs(ref: str, conn=Depends(get_conn)):
    """Old / short link to a project's docs: the header picker is the one filter."""
    return RedirectResponse(f"/docs?project={quote(_or_404(projects.get_project, conn, ref)['slug'])}", status_code=302)


def _links(conn, doc: dict) -> dict[str, int]:
    if not doc["source_id"]:
        return {}
    return {d["path"]: d["id"] for d in docs.list_docs(conn, doc["project_id"], include_index=True)
            if d["source_id"] == doc["source_id"]}


@router.get("/docs/{doc_id:int}", response_class=HTMLResponse)
def doc_page(doc_id: int, request: Request, edit: int = 0, conn=Depends(get_conn)):
    from watson.core import users
    doc = _or_404(docs.get_doc, conn, doc_id)
    html, outline = markdown.render(doc["body"], doc, _links(conn, doc))
    names = users.names(conn)
    return page(request, conn, "doc", active="docs", doc=doc, html=html, outline=outline,
                editing=bool(edit and doc["editable"]), docnav=_nav(conn, _scope(request, conn), doc["project_id"], doc),
                versions=docs.versions(conn, doc_id) if doc["editable"] else [],
                author=names.get(doc["updated_by"] or "", (doc["updated_by"] or "").split("@")[0]),
                pickable=projects.list_projects(conn) if doc["editable"] else [],
                log=activity.recent(conn, "doc", doc_id, limit=20) if doc["editable"] else [])


@router.get("/docs/{doc_id:int}/file")
def doc_file(doc_id: int, path: str, conn=Depends(get_conn)):
    """An image a repo page shows, read from Watson's mirror of that repo (default branch)."""
    from watson.sources.git import GitAdapter
    doc = _or_404(docs.get_doc, conn, doc_id)
    if not doc["source_id"] or not path.lower().endswith(markdown.IMAGE_EXT) or ".." in path.split("/"):
        raise HTTPException(404)
    src = projects.get_source(conn, doc["source_id"])
    repo = GitAdapter().mirror_path(src)
    branch = src["state"].get("branch") or "HEAD"
    proc = subprocess.run(["git", "show", f"{branch}:{path}"], cwd=repo, capture_output=True, timeout=30)
    if proc.returncode != 0 or len(proc.stdout) > 10_000_000:
        raise HTTPException(404)
    return Response(proc.stdout, media_type=mimetypes.guess_type(path)[0] or "application/octet-stream", headers={
        "Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})


# -- JSON API ----------------------------------------------------------------

@api.post("/docs/search")
async def api_search(request: Request, conn=Depends(get_conn)):
    """Quick search (⌘K): pages in the header picker's scope, or everywhere (all: true).
    No words: the recently edited pages."""
    b = await request.json()
    scope = None if b.get("all") else _scope(request, conn)
    q = (b.get("q") or "").strip()
    rows = docs.search(conn, q, project=_scope_ids(scope), limit=12) if q else \
        docs.list_docs(conn, _scope_ids(scope), order="recent", limit=8)
    return {"scope": scope["name"] if scope else None, "recent": not q,
            "results": [{"id": d["id"], "title": d["title"], "project": "Private" if d["project_owner"] else d["project_name"],
                         "path": d["path"], "type": docs.TYPES.get(d["type"] or "", ""),
                         "snippet": markdown.snippet(d.get("snippet")) if d.get("snippet") else ""} for d in rows]}


@api.post("/docs")
async def api_add_doc(request: Request, conn=Depends(get_conn)):
    b = await request.json()
    d = _call(docs.create_doc, conn, ME, b.get("project") or None, b.get("title") or "", b.get("body") or "",
              parent=b.get("parent") or None)
    return {"id": d["id"], "redirect": f"/docs/{d['id']}?edit=1"}


@api.post("/docs/preview")
async def api_preview(request: Request, conn=Depends(get_conn)):
    b = await request.json()
    doc = None
    if b.get("doc"):
        try:
            doc = docs.get_doc(conn, b["doc"])
        except WatsonError:
            pass
    html, _ = markdown.render(b.get("body") or "", doc, _links(conn, doc) if doc else None)
    return {"html": html}


@api.post("/docs/{doc_id:int}")
async def api_update_doc(doc_id: int, request: Request, conn=Depends(get_conn)):
    b = await request.json()
    kwargs = {k: b[k] for k in ("title", "body", "append", "project", "tags", "status", "summary") if k in b}
    if "parent" in b:
        kwargs["parent"] = b["parent"] or None
    d = _call(docs.update_doc, conn, ME, doc_id, **kwargs)
    return {"id": d["id"], "updated_at": d["updated_at"], "message": "Saved"}


@api.post("/docs/{doc_id:int}/delete")
def api_delete_doc(doc_id: int, conn=Depends(get_conn)):
    d = _call(docs.delete_doc, conn, ME, doc_id)
    back = f"/docs/{d['parent_id']}" if d["parent_id"] else f"/docs?project={d['project_slug']}"
    return {"message": f"Deleted {d['title']}", "undo": f"/api/docs/{doc_id}/restore", "redirect": back}


@api.post("/docs/{doc_id:int}/restore")
def api_restore_doc(doc_id: int, conn=Depends(get_conn)):
    d = _call(docs.restore_doc, conn, ME, doc_id)
    return {"message": f"Restored {d['title']}"}


@api.post("/docs/{doc_id:int}/versions/{version_id:int}/restore")
def api_restore_version(doc_id: int, version_id: int, conn=Depends(get_conn)):
    _call(docs.restore_version, conn, ME, doc_id, version_id)
    return {"message": "Older version restored"}


@api.post("/sources/{source_id:int}/docs")
async def api_source_docs(source_id: int, request: Request, conn=Depends(get_conn)):
    on = bool((await request.json()).get("on"))
    r = _call(docs.set_source_docs, conn, ME, source_id, on)
    if on:
        routes._sync_soon()
    return {"message": f"Reading docs/ of {r['source']}" if on else f"Docs of {r['source']} off ({r['removed']} pages removed)"}


router.include_router(api)
