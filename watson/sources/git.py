"""Git source adapter (GitHub and GitLab repos).

- Each linked repo is a bare mirror in data/repos/<owner>__<repo>.git (GitHub)
  or data/repos/<host>__<group>__<repo>.git (other hosts). Files are
  read with `git show <rev>:<path>`; there is no working tree, and my own
  working copies in ~/KrankyKoder are never touched. Watson never pushes.
- Auth: GitHub via the gh credential helper (global git config). GitLab hosts
  via a read_repository token in the macOS Keychain (account "watson", service
  "watson-gitlab", or "watson-gitlab-<host>" for self-hosted), supplied only to
  Watson's own git commands by an inline credential helper.
- check(): `git fetch` (cheap), then hash the blob ids of the task files. The
  AI only runs when that hash changes.
- Task files, in order of preference:
    1. TASKS.md exists        -> TASKS.md + its `task_files` (parser, no AI)
    2. confirmed file list    -> source.config['task_files'], interpreted by AI
    3. neither                -> AI discovers the files, a confirm_task_files
                                 review shows me which were used. If there are
                                 no candidate files or the AI finds no tasks,
                                 nothing is asked (status none_found); it looks
                                 again when candidate files change.
  Rejected files pause the repo quietly (no error) until a TASKS.md appears or
  files are set with `watson source files`.
"""
import hashlib
import json
import logging
import os
import re
import subprocess

from watson import ai, config
from watson.core import WatsonError, activity
from watson.core.projects import GITLAB_HOSTS, get_source, update_source
from watson.sources import ghhooks, tasksmd
from watson.sources.base import Snapshot, SourceAdapter, SourceItem

log = logging.getLogger(__name__)

CANDIDATE = re.compile(r"(?i)(^|/)[^/]*(todo|task|roadmap|backlog|plan|milestone|issues|notes"
                       r"|readme|changelog|status)[^/]*\.(md|markdown|txt|org)$")
MAX_FILE_BYTES = 60_000
MAX_CANDIDATES = 25

STATUS_ENUM = ["todo", "in_progress", "to_deploy", "blocked", "deferred", "done"]
AI_TASK_SCHEMA = {
    "type": "object",
    "properties": {
        "task_files": {"type": "array", "items": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "why": {"type": "string"}},
            "required": ["path", "why"]}},
        "tasks": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "file": {"type": "string"},
                "line": {"type": "integer"},
                "title": {"type": "string"},
                "status": {"type": "string", "enum": STATUS_ENUM},
                "priority": {"type": ["string", "null"], "enum": ["urgent", "high", "medium", "low", None]},
                "due_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
                "blocked_reason": {"type": ["string", "null"]},
                "details": {"type": "string"},
            },
            "required": ["file", "line", "title", "status", "priority", "due_date",
                         "blocked_reason", "details"]}},
    },
    "required": ["task_files", "tasks"],
}


def keychain_service(host: str) -> str:
    return "watson-gitlab" if host == "gitlab.com" else f"watson-gitlab-{host}"


def _credential_env() -> dict:
    """Per-command git config: a credential helper per GitLab host reading the Keychain."""
    env = {}
    for i, host in enumerate(sorted(GITLAB_HOSTS)):
        helper = ("!f() { test \"$1\" = get || exit 0; echo username=oauth2; "
                  f"echo \"password=$(/usr/bin/security find-generic-password -a watson -s {keychain_service(host)} -w)\"; }}; f")
        env[f"GIT_CONFIG_KEY_{i}"] = f"credential.https://{host}.helper"
        env[f"GIT_CONFIG_VALUE_{i}"] = helper
    env["GIT_CONFIG_COUNT"] = str(len(GITLAB_HOSTS))
    return env


def _git(*args: str, cwd=None, timeout: int = 300) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **_credential_env()}
    proc = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=timeout)
    if proc.returncode != 0:
        raise WatsonError(f"git {args[0]} failed: {proc.stderr.strip()[-400:]}")
    return proc.stdout


class GitAdapter(SourceAdapter):
    kind = "git"

    def mirror_path(self, source: dict):
        host, path = source["locator"].split("/", 1)
        name = path.replace("/", "__")
        return config.REPOS_DIR / ((name if host == "github.com" else f"{host}__{name}") + ".git")

    def ensure_mirror(self, source: dict):
        path = self.mirror_path(source)
        if not path.exists():
            config.REPOS_DIR.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".cloning")
            if tmp.exists():
                subprocess.run(["rm", "-rf", str(tmp)], check=True)
            log.info("Mirroring %s", source["config"]["url"])
            _git("clone", "--mirror", "--quiet", source["config"]["url"], str(tmp), timeout=1800)
            tmp.rename(path)
        return path

    # -- check -----------------------------------------------------------------

    def check(self, conn, source: dict, force: bool = False) -> Snapshot | None:
        cfg = ghhooks.config_for(source)  # first sync of a GitHub repo: make sure pushes reach Watson
        if cfg is not None:
            update_source(conn, source["id"], config=cfg)
            source = {**source, "config": cfg}
        repo = self.ensure_mirror(source)
        _git("fetch", "--prune", "--quiet", "origin", cwd=repo)
        branch = source["config"].get("branch") or _git(
            "symbolic-ref", "--short", "HEAD", cwd=repo).strip()
        rev = _git("rev-parse", f"refs/heads/{branch}", cwd=repo).strip()
        if source["config"].get("docs"):  # docs/ pages, whatever happens with tasks (own cheap check)
            from watson.sources import gitdocs
            gitdocs.sync(conn, source, repo, rev, branch, _git, force=force)
            source = get_source(conn, source["id"])
        mode, files = self._task_files(repo, rev, source)
        if mode == "off":  # I said this repo's files aren't task lists: nothing to read
            update_source(conn, source["id"], state={**source["state"], "revision": rev, "branch": branch})
            return None
        blobs = self._blobs(repo, rev, files)
        content_hash = hashlib.sha256(
            json.dumps([mode, sorted(blobs.items())]).encode()).hexdigest()
        state = {**source["state"], "revision": rev, "branch": branch}
        if not force and content_hash == source["state"].get("content_hash"):
            update_source(conn, source["id"], state=state)
            return None
        contents = {p: self._read(repo, rev, p) for p in sorted(blobs)}
        return Snapshot(content_hash=content_hash, revision=rev,
                        payload={"mode": mode, "branch": branch, "files": contents,
                                 "missing": sorted(set(files) - set(blobs))})

    def _task_files(self, repo, rev: str, source: dict) -> tuple[str, list[str]]:
        listing = _git("ls-tree", "-r", "--name-only", rev, cwd=repo).splitlines()
        tasks_md = next((p for p in listing if p.lower() == "tasks.md"), None)
        if tasks_md:
            fm, _, _ = tasksmd.split_frontmatter(self._read(repo, rev, tasks_md))
            return "tasksmd", [tasks_md, *tasksmd.task_files(fm)]
        cfg = source["config"]
        if cfg.get("task_files_status") == "rejected":
            return "off", []
        if cfg.get("task_files"):
            return "ai", list(cfg["task_files"])
        candidates = [p for p in listing if CANDIDATE.search(p)
                      and not p.startswith(("node_modules/", "vendor/", "."))]
        return "discover", sorted(candidates, key=lambda p: (p.count("/"), p))[:MAX_CANDIDATES]

    def _blobs(self, repo, rev: str, files: list[str]) -> dict[str, str]:
        if not files:
            return {}
        out = _git("ls-tree", rev, "--", *files, cwd=repo)
        blobs = {}
        for line in out.splitlines():
            meta, path = line.split("\t", 1)
            blobs[path] = meta.split()[2]
        return blobs

    def _read(self, repo, rev: str, path: str) -> str:
        return _git("show", f"{rev}:{path}", cwd=repo)[:MAX_FILE_BYTES]

    # -- extract ---------------------------------------------------------------

    def extract(self, conn, source: dict, snapshot: Snapshot, run_id: int) -> list[SourceItem]:
        mode, files = snapshot.payload["mode"], snapshot.payload["files"]
        base = "https://" + source["locator"]
        branch = snapshot.payload["branch"]

        blob = "/-/blob/" if source["locator"].split("/", 1)[0] in GITLAB_HOSTS else "/blob/"

        def link(path: str, line: int | None) -> str:
            return f"{base}{blob}{branch}/{path}" + (f"#L{line}" if line else "")

        if mode == "tasksmd":
            return [item for path, text in files.items()
                    for item in tasksmd.parse_file(path, text, link)]
        return self._ai_extract(conn, source, snapshot, mode, link, run_id)

    def _ai_extract(self, conn, source, snapshot, mode, link, run_id) -> list[SourceItem]:
        files = snapshot.payload["files"]
        if not files:  # nothing that looks like a task list: no AI, nothing to ask
            if mode == "discover":
                self._propose_files(conn, source, {}, run_id)
            return []
        numbered = "\n\n".join(
            f"=== FILE: {path} ===\n" + "\n".join(f"{i:>4}| {l}" for i, l in
                                                  enumerate(text.splitlines(), 1))
            for path, text in files.items())
        ask = ("Some of these files may not contain tasks. Pick the files that track work to "
               "do (task lists, TODOs, roadmaps with statuses) and list them in task_files with "
               "a short reason; ignore ordinary docs.") if mode == "discover" else (
               "These files were confirmed as the repo's task files; list them all in task_files.")
        prompt = (
            f"Repository {source['locator']} has no TASKS.md. Extract its open and finished "
            f"work items.\n{ask}\n\n"
            "For each task give: file, line number (from the left margin), a concise title "
            "using the file's own wording, status (todo / in_progress / to_deploy / blocked / deferred / "
            "done, from checkboxes, headings, labels or words like WIP, blocked, later, done), "
            "priority if stated, due_date (YYYY-MM-DD) if stated, blocked_reason if blocked or "
            "deferred, and details (sub-points, or empty). Don't invent tasks from prose that "
            "isn't describing work to do. Don't include section headings as tasks.\n\n" + numbered)
        out = ai.ask_json(prompt, AI_TASK_SCHEMA)
        chosen = {f["path"]: f["why"] for f in out["task_files"] if f["path"] in files}
        if mode == "discover":
            self._propose_files(conn, source, chosen, run_id)
        items = []
        for t in out["tasks"]:
            if t["file"] not in files or not t["title"].strip():
                continue
            items.append(SourceItem(
                ref=t["file"], title=t["title"].strip(), status=t["status"],
                priority=t["priority"], due_date=t["due_date"], blocked_reason=t["blocked_reason"],
                details=t["details"], url=link(t["file"], t["line"]),
                raw={"file": t["file"], "line": t["line"], "ai": True}))
        return items

    def _propose_files(self, conn, source, chosen: dict, run_id: int) -> None:
        from watson.core import reviews
        if not chosen:  # no tasks in this repo: don't ask me to confirm an empty list
            update_source(conn, source["id"], config={**source["config"], "task_files": [],
                                                      "task_files_status": "none_found"})
            reviews.auto_resolve_source(conn, "confirm_task_files", source["id"], "no task files found")
            return
        cfg = {**source["config"], "task_files": sorted(chosen), "task_files_status": "proposed"}
        update_source(conn, source["id"], config=cfg)
        reviews.open_review(conn, "confirm_task_files", source_id=source["id"],
                            payload={"files": chosen, "run_id": run_id})

    def resolve_review(self, conn, actor, review: dict, decision: str) -> None:
        """confirm_task_files: 'confirm' keeps the AI's file list for every later scan."""
        source = get_source(conn, review["source_id"])
        cfg = dict(source["config"])
        if decision == "confirm":
            cfg["task_files"] = sorted(review["payload"]["files"])
            cfg["task_files_status"] = "confirmed"
        else:
            cfg["task_files_status"] = "rejected"
        update_source(conn, source["id"], config=cfg)
        activity.log(conn, actor, "source", source["id"], "task_files_" + decision,
                     {"task_files": [None, cfg.get("task_files")]})

    def set_task_files(self, conn, actor, source_id: int, files: list[str]) -> None:
        source = get_source(conn, source_id)
        cfg = {**source["config"], "task_files": sorted(files), "task_files_status": "confirmed"}
        update_source(conn, source_id, config=cfg)
        activity.log(conn, actor, "source", source_id, "task_files_set",
                     {"task_files": [source["config"].get("task_files"), cfg["task_files"]]})
