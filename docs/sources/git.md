---
title: Git repos
type: reference
summary: "How Watson reads GitHub and GitLab repos: mirrors, auth, TASKS.md and other task files, the project website and logo, and unlinking."
tags: sources, git, github, gitlab
status: current
updated: 2026-12-26
---

# Git repos

Code: `watson/sources/git.py`, `tasksmd.py`, `projectmeta.py`. A repo is linked
on its project page (Repos & sheets). Watson only reads mirrors and never
touches working copies in `~/KrankyKoder/*`
([decision](../decisions/2026-11-28-watson-never-writes-to-repos.md)).

## Hosts and mirrors

- GitHub (`owner/repo` or URL) and GitLab (full URL, nested groups OK;
  self-hosted hosts via `WATSON_GITLAB_HOSTS`).
- Mirrors are `git clone --mirror` in `data/repos/<owner>__<repo>.git` (GitHub)
  or `<host>__<group>__<repo>.git` (GitLab), read with `git show`. Watson reads
  the default branch only.
- Auth: GitHub via the gh credential helper; GitLab via a `read_repository`
  token in the macOS Keychain (account `watson`, service `watson-gitlab`, or
  `watson-gitlab-<host>`), passed only to Watson's git commands (`GIT_CONFIG_*`
  env in `sources/git.py`). Settings → Code hosts shows both.
- Source links use `/blob/` (GitHub) or `/-/blob/` (GitLab).
- The cheap check is the fetch plus a hash of the task files' blob ids.

## TASKS.md

Every repo follows the `watson-tasks` skill format (`skills/watson-tasks/SKILL.md`).
Watson reads TASKS.md plus every file under `task_files`; files never contain
task IDs. Parsed metadata (`sources/tasksmd.py`): `priority`, `due`, `tags`
(comma-separated), `blocked-by` / `reason`, `effort`; other keys (`owner`,
`client`, `done`) are kept in the raw snapshot. An optional `url:` (or
`website:`) in TASKS.md frontmatter sets the project's website when no person
has set one. The skill and the parser must stay in step.

## Repos without TASKS.md

The first run's AI picks the files (`task_files_status: proposed`) and opens a
`confirm_task_files` review. Confirm → stored in `sources.config.task_files`
and reused on every scan; reject → the source is paused quietly (no error)
until a TASKS.md appears or `watson source files <id> <paths>`. No candidate
files, or the AI finds no tasks → `none_found`, no review; it looks again only
when the candidate files change.

## Docs

With `sources.config.docs` on, the same check also reads the repo's `docs/`
folder ([docs-feature.md](../docs-feature.md)).

## Project website and logo

`sources/projectmeta.py`: the project website is the person's > TASKS.md `url:`
> the AI's pick from URLs in the repos (weekly). The logo is the site's
apple-touch-icon or favicon, saved in `data/icons/` and served at `/icons/<file>`.

## Unlinking

Project page → Repos & sheets → Unlink (`projects.unlink_source`): the source
is disabled (hidden, no syncs); its tasks that another enabled source also
lists move to that source, the rest are deleted (tombstoned); its repo docs
leave Watson. Linking it again re-enables it.
