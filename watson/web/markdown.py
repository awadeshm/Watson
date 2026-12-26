"""Markdown -> HTML for doc pages (server-side, no JS).

CommonMark plus tables, strikethrough and task lists. Raw HTML in a doc is shown
as text, never rendered (docs come from repos and people). For pages from a repo,
relative links are resolved against the file's folder: a link to another page of
the same repo opens that page in Watson (anchor kept), an image is served from the
mirror (/docs/<id>/file?path=...), any other repo file opens on GitHub / GitLab.
Headings get GitHub-style ids; h2 / h3 make the page outline.
"""
import posixpath
import re
from html import escape
from urllib.parse import quote, urlsplit

from markdown_it import MarkdownIt
from mdit_py_plugins.tasklists import tasklists_plugin

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif")
_md = (MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False})
       .enable(["table", "strikethrough"]).use(tasklists_plugin))


def slugify(text: str) -> str:
    s = re.sub(r"[^\w\- ]+", "", text.strip().lower())
    return re.sub(r"\s", "-", s) or "section"


def _external(href: str) -> bool:
    return bool(urlsplit(href).scheme) or href.startswith("//")


def render(body: str, doc: dict | None = None, links: dict[str, int] | None = None) -> tuple[str, list[dict]]:
    """-> (html, outline [{level, text, id}]). doc: the page (path, url, id, source_id);
    links: path -> page id for the same repo's pages."""
    tokens = _md.parse(body or "")
    outline, used = [], {}
    base = ""
    if doc and doc.get("source_id") and doc.get("url") and doc.get("path") and doc["url"].endswith(doc["path"]):
        base = doc["url"][: -len(doc["path"])]  # https://github.com/o/r/blob/main/
    folder = posixpath.dirname(doc["path"]) if doc and doc.get("path") else ""

    def resolve(href: str, image: bool) -> str:
        if not href or href.startswith("#") or _external(href) or not base:
            return href
        path, _, anchor = href.partition("#")
        path = path.split("?", 1)[0]
        full = posixpath.normpath(path.lstrip("/") if path.startswith("/") else posixpath.join(folder, path))
        if full.startswith(".."):
            return href
        if not image and links and full in links:
            return f"/docs/{links[full]}" + (f"#{anchor}" if anchor else "")
        if image or full.lower().endswith(IMAGE_EXT):
            return f"/docs/{doc['id']}/file?path={quote(full)}"
        return base + full + (f"#{anchor}" if anchor else "")

    def walk(toks):
        for i, t in enumerate(toks):
            if t.type == "heading_open":
                inline = toks[i + 1]
                text = "".join(c.content for c in (inline.children or []) if c.type in ("text", "code_inline"))
                slug = slugify(text)
                n = used.get(slug, 0)
                used[slug] = n + 1
                hid = slug if not n else f"{slug}-{n}"
                t.attrSet("id", hid)
                if t.tag in ("h2", "h3"):
                    outline.append({"level": int(t.tag[1]), "text": text, "id": hid})
            elif t.type == "link_open":
                href = str(t.attrGet("href") or "")
                new = resolve(href, False)
                t.attrSet("href", new)
                if _external(new):
                    t.attrSet("target", "_blank")
                    t.attrSet("rel", "noopener")
            elif t.type == "image":
                t.attrSet("src", resolve(str(t.attrGet("src") or ""), True))
                t.attrSet("loading", "lazy")
            if t.children:
                walk(t.children)

    walk(tokens)
    html = _md.renderer.render(tokens, _md.options, {})
    html = html.replace("<table>", '<div class="table-wrap"><table>').replace("</table>", "</table></div>")
    return html, outline


def snippet(text: str | None) -> str:
    """A search snippet with hits as [[...]] -> safe HTML with <mark>."""
    out = escape(text or "")
    return out.replace("[[", "<mark>").replace("]]", "</mark>")
