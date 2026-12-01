#!/bin/sh
# Make Watson's Claude Code skills available in every project on this Mac:
# ~/.claude/skills/<name> -> this repo's skills/<name> (edit them here, commit,
# and every project picks the change up), plus a pointer in ~/.claude/CLAUDE.md.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$HOME/.claude/skills"
for dir in "$repo"/skills/*/; do
  name=$(basename "$dir")
  ln -sfn "${dir%/}" "$HOME/.claude/skills/$name"
  echo "linked ~/.claude/skills/$name"
done
md="$HOME/.claude/CLAUDE.md"
if ! grep -q "watson-tasks" "$md" 2>/dev/null; then
  cat >> "$md" <<'MD'

## Task management (all repos)
Every repo keeps its tasks in TASKS.md and the files it lists, read by Watson.
Use the `watson-tasks` skill at the start of work and whenever work is planned,
started, finished, blocked or dropped, or when I mention a new task.
MD
  echo "added the task pointer to ~/.claude/CLAUDE.md"
fi
