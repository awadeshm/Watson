"""Admin CLI: `watson <command>`. Acts as me (actor 'me', via 'cli')."""
import argparse
import json
import logging
import sys

from watson import db, logs
from watson.core import WatsonError, activity, projects, reviews, runs, tasks
from watson.model import PRIORITIES, PROJECT_TYPES, me

ME = me("cli")


def _kv(pairs: list[str]) -> dict:
    out = {}
    for p in pairs:
        if "=" not in p:
            raise WatsonError(f"Expected field=value, got {p!r}")
        k, v = p.split("=", 1)
        out[k.strip().replace("-", "_")] = v
    return out


def _print_tasks(rows: list[dict]) -> None:
    for t in rows:
        flags = "".join([
            "!" if t["overdue"] else "",
            "×" if t["removed_from_source"] else "",
            "*" if t["auto_detected"] else "",
        ])
        due = f" due {t['due_date']}" if t["due_date"] else ""
        print(f"{t['ref']:>7} {flags:3} [{t['status_label']:<11}] {(t['priority'] or '-'):<6} "
              f"{(t['project_name'] or '-')[:14]:<14} {t['title']}{due}")
    print(f"({len(rows)} tasks; * auto-detected, × removed from source, ! overdue)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="watson")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create / migrate watson.db")

    p = sub.add_parser("project", help="projects")
    psub = p.add_subparsers(dest="sub", required=True)
    a = psub.add_parser("add")
    a.add_argument("name")
    a.add_argument("--type", required=True, help=", ".join(PROJECT_TYPES))
    a.add_argument("--priority", default="medium", help=", ".join(PRIORITIES))
    a.add_argument("--repo", action="append", default=[], help="owner/repo (repeatable)")
    a.add_argument("--context", default="")
    a.add_argument("--key", help="task ID prefix, e.g. PE (default: derived from the name)")
    a.add_argument("--url", help="website (default: Watson looks for it in the repos)")
    psub.add_parser("list")
    s = psub.add_parser("meta", help="find missing websites (AI, weekly) and fetch logos now")
    s.add_argument("project", nargs="?")
    s.add_argument("--force", action="store_true", help="re-check even if checked this week")
    s = psub.add_parser("show")
    s.add_argument("project")
    s = psub.add_parser("set", help="watson project set pdfeddie priority=high")
    s.add_argument("project")
    s.add_argument("fields", nargs="+")
    s = psub.add_parser("link", help="link a repo")
    s.add_argument("project")
    s.add_argument("repo")

    t = sub.add_parser("task", help="tasks")
    tsub = t.add_subparsers(dest="sub", required=True)
    a = tsub.add_parser("add")
    a.add_argument("title")
    a.add_argument("--project")
    a.add_argument("fields", nargs="*", help="field=value (status, priority, due_date, ...)")
    ls = tsub.add_parser("list")
    ls.add_argument("--project")
    ls.add_argument("--status", action="append")
    ls.add_argument("--all", action="store_true", help="include done and archived")
    s = tsub.add_parser("show")
    s.add_argument("task")
    s = tsub.add_parser("set", help="watson task set PE-3 status=done priority=high")
    s.add_argument("task")
    s.add_argument("fields", nargs="+")

    r = sub.add_parser("review", help="Needs review queue")
    rsub = r.add_subparsers(dest="sub", required=True)
    rsub.add_parser("list")
    s = rsub.add_parser("resolve")
    s.add_argument("review_id", type=int)
    s.add_argument("decision")

    s = sub.add_parser("sync", help="sync sources now")
    s.add_argument("--source", type=int, help="source id (default: all)")
    s.add_argument("--force", action="store_true", help="re-read even if nothing changed")

    src = sub.add_parser("source", help="sources (linked repos)")
    ssub = src.add_subparsers(dest="sub", required=True)
    ssub.add_parser("list")
    s = ssub.add_parser("files", help="set a repo's task files (no TASKS.md)")
    s.add_argument("source_id", type=int)
    s.add_argument("paths", nargs="+")
    s = ssub.add_parser("docs", help="read a repo's docs/ folder into Docs (on) or not (off)")
    s.add_argument("source_id", type=int)
    s.add_argument("state", choices=["on", "off"])

    s = sub.add_parser("runs", help="recent sync runs")
    s.add_argument("--limit", type=int, default=15)

    s = sub.add_parser("activity", help="recent activity log")
    s.add_argument("--limit", type=int, default=30)

    args = ap.parse_args(argv)
    logs.setup(logging.WARNING)
    conn = db.connect()
    try:
        return _run(conn, args)
    except WatsonError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


def _run(conn, args) -> int:
    if args.cmd == "init":
        from watson.core import users
        version = db.migrate(conn)
        users.seed(conn)
        print(f"watson.db ready at {db.config.DB_PATH} (schema v{version})")
    elif args.cmd == "project":
        if args.sub == "add":
            pr = projects.create_project(conn, ME, args.name, args.type, args.priority,
                                         args.context, args.repo, key=args.key, url=args.url)
            print(f"Created project {pr['name']} (key {pr['key']})")
        elif args.sub == "list":
            for pr in projects.list_projects(conn):
                repos = ", ".join(s["locator"] for s in pr["sources"]) or "no repos"
                print(f"{pr['key']:<5} {pr['slug']:<16} {PROJECT_TYPES[pr['type']]:<12} {pr['priority']:<7} "
                      f"todo {pr['n_todo']} · doing {pr['n_in_progress']} · blocked {pr['n_blocked']}"
                      f" · overdue {pr['n_overdue']} · {repos}")
        elif args.sub == "show":
            print(json.dumps(projects.get_project(conn, args.project), indent=2, default=str))
        elif args.sub == "set":
            pr = projects.update_project(conn, ME, args.project, **_kv(args.fields))
            print(f"{pr['name']}: type {pr['type']}, priority {pr['priority']}, website {pr['url'] or '-'}")
        elif args.sub == "meta":
            from watson.sources import projectmeta
            for r in projectmeta.refresh(conn, args.project, force=args.force):
                print(r)
        elif args.sub == "link":
            src = projects.link_repo(conn, ME, args.project, args.repo)
            print(f"Linked {src['locator']} (source {src['id']})")
    elif args.cmd == "task":
        if args.sub == "add":
            t = tasks.add_task(conn, ME, args.title, project=args.project, **_kv(args.fields))
            print(f"Added {t['ref']}: {t['title']}")
        elif args.sub == "list":
            _print_tasks(tasks.list_tasks(conn, project=args.project, status=args.status,
                                          include_closed=args.all))
        elif args.sub == "show":
            t = tasks.get_task(conn, args.task)
            t["activity"] = activity.recent(conn, "task", t["id"])
            print(json.dumps(t, indent=2, default=str))
        elif args.sub == "set":
            applied = tasks.update_task(conn, ME, args.task, **_kv(args.fields))
            for k, (old, new) in applied.items():
                print(f"{k}: {old!r} -> {new!r}")
            if not applied:
                print("No change")
    elif args.cmd == "review":
        if args.sub == "list":
            for r in reviews.list_reviews(conn):
                print(f"#{r['id']:<4} {r['kind']:<20} {r['task_ref'] or '':<7} "
                      f"{r['project_name'] or ''}: {r['task_title'] or json.dumps(r['payload'])}")
        else:
            r = reviews.resolve(conn, ME, args.review_id, args.decision)
            print(f"Review #{r['id']} resolved: {r['resolution']}")
    elif args.cmd == "sync":
        from watson.sources import sync
        results = ([sync.sync_source(conn, args.source, "manual", args.force)] if args.source
                   else sync.sync_all(conn, "manual", args.force))
        for r in results:
            print(f"{r['source']}: {r['status']}, {r['summary']}")
    elif args.cmd == "source":
        if args.sub == "list":
            for s in projects.list_sources(conn):
                print(f"{s['id']:>3} {s['kind']:<4} {s['locator']:<36} last ok {s['last_success_at'] or '-'}"
                      f"  {('ERROR ' + s['last_error']) if s['last_error'] else ''}")
                print(f"      config {json.dumps(s['config'])}  state {json.dumps(s['state'])[:100]}")
        elif args.sub == "docs":
            from watson.core import docs
            r = docs.set_source_docs(conn, ME, args.source_id, args.state == "on")
            print(f"Docs of {r['source']}: {args.state}" + (f" ({r['removed']} pages removed)" if r["removed"] else "")
                  + (" - read on the next sync (watson sync)" if args.state == "on" else ""))
        else:
            from watson.sources import registry
            src = projects.get_source(conn, args.source_id)
            registry.adapter(src["kind"]).set_task_files(conn, ME, src["id"], args.paths)
            print(f"Task files for {src['name']}: {', '.join(args.paths)}")
    elif args.cmd == "runs":
        for r in reversed(runs.recent(conn, args.limit)):
            print(f"#{r['id']:<4} {r['started_at']} {r['kind']} src {r['source_id']} {r['trigger']:<8}"
                  f" {r['status']:<7} {r['summary'] or r['error'] or ''}")
    elif args.cmd == "activity":
        for a in reversed(activity.recent(conn, limit=args.limit)):
            print(f"{a['at']} {a['actor']:<6} via {a['via']:<6} {a['entity']} {a['entity_id']} "
                  f"{a['action']} {json.dumps(a['changes'], default=str)[:120]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
