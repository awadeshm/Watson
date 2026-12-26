# Shared Claude Code skills

Skills here apply to every repo, on every machine where they're installed.
This folder is the master copy: edit here, commit, push.

| Skill | What it does |
|---|---|
| `watson-tasks` | The TASKS.md / `tasks/*.md` format Watson reads. Claude uses it at the start of work and whenever work is planned, started, finished, blocked or dropped. |
| `watson-docs` | The `docs/` format Watson reads (one topic per file, frontmatter, `docs/README.md` index), and how to move a repo's scattered docs into it. Claude uses it at the start of work and whenever setup, deploy, APIs, architecture or a decision changes. |

Claude Code looks for skills in `~/.claude/skills/<name>/SKILL.md`, and reads
`~/.claude/CLAUDE.md` in every project.

## Install on a machine

### Option A: clone (stays up to date with `git pull`)

```sh
git clone https://github.com/awadeshm/Watson.git ~/krankykoder/watson
~/krankykoder/watson/deploy/install-skills.sh
```

The script symlinks each skill into `~/.claude/skills/` and adds
"Task management (all repos)" and "Documentation (all repos)" sections to
`~/.claude/CLAUDE.md` (once each).

Refresh: `git -C ~/krankykoder/watson pull`. Nothing else is needed; the link
points at the repo. Re-run the script only when a new skill is added here.

Used on: Mac Mini (Watson host).

### Option B: download the file (no clone)

```sh
mkdir -p ~/.claude/skills/watson-tasks
curl -fsSL https://raw.githubusercontent.com/awadeshm/Watson/main/skills/watson-tasks/SKILL.md \
  -o ~/.claude/skills/watson-tasks/SKILL.md

# first time only (running it again adds the section twice):
cat >> ~/.claude/CLAUDE.md <<'EOF'

## Task management (all repos)
Every repo keeps its tasks in TASKS.md and the files it lists, read by Watson.
Use the `watson-tasks` skill at the start of work and whenever work is planned,
started, finished, blocked or dropped, or when I mention a new task.
EOF
```

For docs, the same with `watson-docs` in both paths, and this section once:

```sh
cat >> ~/.claude/CLAUDE.md <<'EOF'

## Documentation (all repos)
Every repo keeps its docs in docs/ (index: docs/README.md), read by Watson.
Use the `watson-docs` skill at the start of work and whenever setup, deploy,
APIs, architecture or a decision changes, or when I ask to document something.
EOF
```

Refresh: re-run only the `curl` lines.

Used on: MacBook (laptop).

## Check it works

Open Claude Code in any repo and type `/watson-tasks` (or run `/skills`). It
should load. Or, from a terminal:

```sh
claude -p "Is a skill named watson-tasks available to you? One line."
```

## Notes

- `~/.claude/skills/synced/` is managed by Claude (skills from the claude.ai
  account). Don't put anything there.
- The Claude desktop app keeps its own skills folder (under
  `~/Library/Application Support/Claude/`). Skills installed here don't show
  there, and neither do they on claude.ai or claude.ai/code. To have a skill
  there too, upload `SKILL.md` on claude.ai (Settings → Capabilities → Skills)
  and re-upload after each edit.
- In each repo, the "Task management" section of its CLAUDE.md should just point
  at the skill:

  ```markdown
  ## Task management
  Tasks live in TASKS.md and the files it lists, in the format of the
  `watson-tasks` skill. Use that skill whenever work is planned, started,
  finished, blocked or dropped.
  ```
- Keep `watson-tasks` in step with Watson's parser (`watson/sources/tasksmd.py`),
  and `watson-docs` in step with Watson's docs reader (`watson/sources/gitdocs.py`).
