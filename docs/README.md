---
project: Watson
type: index
updated: 2026-12-26
include:
  - skills/README.md: installing the shared Claude Code skills on a machine (kept next to the skills)
---

# Docs

Internal documentation for Watson, Awadesh's work assistant: how it is built,
run and reached, and why. Tasks are in [TASKS.md](../TASKS.md); instructions
for Claude are in [CLAUDE.md](../CLAUDE.md).

## Start here
| Doc | What it covers |
|---|---|
| [architecture.md](architecture.md) | The parts (sources, AI layer, core, board, MCP), the SQLite store and a map of the code. |
| [data-model.md](data-model.md) | The tables in watson.db and the task fields: statuses, tags, logged date, subtasks, assignee. |
| [task-ownership.md](task-ownership.md) | Which task fields Watson syncs and which become a person's, actors, auto-archive, deleting, tasks gone from their source, task IDs. |
| [people-and-access.md](people-and-access.md) | Owner and members, project and company access, private Inboxes and private rows. |

## Sources
| Doc | What it covers |
|---|---|
| [sources/sync.md](sources/sync.md) | The adapter contract, how reconcile matches and dedups tasks, sync triggers and GitHub webhooks. |
| [sources/git.md](sources/git.md) | GitHub and GitLab repos: mirrors, auth, TASKS.md and other task files, website and logo, unlinking. |
| [sources/sheets.md](sources/sheets.md) | Google Sheets and Excel task trackers: linking, the one-time AI mapping, rows to tasks. |
| [sources/google-accounts.md](sources/google-accounts.md) | Connecting Google accounts, what each check reads, the Gmail quota, calendar events and meetings. |
| [sources/email-tasks.md](sources/email-tasks.md) | Turning actionable email threads into tasks, supporting emails, what is never a task. |
| [sources/meetings.md](sources/meetings.md) | How meeting notes arrive, become one meeting and its tasks, and get shareable minutes. |
| [sources/whatsapp.md](sources/whatsapp.md) | Reading chosen WhatsApp chats through the copier's read-only database copy. |

## Interfaces
| Doc | What it covers |
|---|---|
| [board.md](board.md) | The board's layout, header picker, Mine / All, every view and how the front end is built. |
| [docs-feature.md](docs-feature.md) | Docs in Watson: repo docs/ folders and pages written in Watson, editing, versions, search. |
| [mcp-server.md](mcp-server.md) | The claude.ai connector: URL, tools and the OAuth 2.1 flow. |
| [claude-ai.md](claude-ai.md) | The texts to paste into claude.ai: Project instructions, morning overview, Claude Meetings routine. |

## Operations
| Doc | What it covers |
|---|---|
| [operations.md](operations.md) | Installing and restarting the service, logs, a test copy, shared skills, renewing the Claude token, where secrets live. |
| [public-access.md](public-access.md) | The Cloudflare Tunnel and Access app, login, and what each hostname serves. |

## Decisions
| Date | Decision |
|---|---|
| 2026-11-28 | [Watson never writes to repos](decisions/2026-11-28-watson-never-writes-to-repos.md) |
| 2026-11-29 | [Watson is the source of truth for tasks](decisions/2026-11-29-watson-is-the-source-of-truth.md) |
| 2026-12-02 | [Watson's AI runs on the Claude subscription](decisions/2026-12-02-ai-on-the-claude-subscription.md) |
| 2026-12-02 | [Deleted tasks stay as tombstones](decisions/2026-12-02-deletes-are-tombstones.md) |
| 2026-12-26 | [Repo docs come from the default branch only](decisions/2026-12-26-docs-from-the-default-branch-only.md) |
