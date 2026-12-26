---
title: MCP server
type: reference
summary: "The remote MCP connector used from claude.ai: URL, tools, and the OAuth 2.1 flow that protects it."
tags: mcp, claude, oauth
status: current
updated: 2026-12-26
---

# MCP server

Code: `watson/mcp_server.py`, `watson/core/oauth.py`, `watson/web/oauth.py`.
What to paste into claude.ai is in [claude-ai.md](claude-ai.md).

## Endpoint

`https://watson-mcp.awade.sh/mcp`: streamable HTTP (stateless, JSON responses),
served by the Watson service. Every tool acts as `me('mcp')` through
`watson.core`, as the person who connected that Claude.

## Tools

| Group | Tools |
|---|---|
| Overview | get_open_work, plan_day, review_queue |
| Projects | list_projects, get_project, list_companies, onboard_project, set_project_priority, update_project |
| Tasks | get_task, search_tasks, add_task, update_task (incl. `parent`: file as a subtask; tags / add_tags / remove_tags; logged), delete_task |
| Reviews | resolve_review, approve_archive |
| Sources | sync_now |
| Meetings | add_meeting_notes, new_meeting_ids, list_meetings, get_meeting |
| Docs | search_docs, list_docs, get_doc, add_doc, update_doc |

## Auth (OAuth 2.1)

- Discovery: `/.well-known/oauth-protected-resource` and
  `/.well-known/oauth-authorization-server` on the MCP host; the issuer is the
  MCP host.
- Dynamic client registration at `/oauth/register`; redirect URIs limited to
  https://claude.ai, https://claude.com and http://localhost / 127.0.0.1.
- The consent page `/oauth/authorize` is served only on the board host, so
  Cloudflare Access + the JWT check decide who can approve.
- Authorization code + PKCE S256, public clients. Access tokens 1 h, refresh
  tokens 30 days, rotated; a reused refresh token or replayed code revokes the
  grant. Only SHA-256 hashes are stored (`oauth_clients` / `oauth_codes` /
  `oauth_tokens`).
- `/mcp` on the MCP host needs `Authorization: Bearer`; otherwise 401 with
  `WWW-Authenticate: Bearer resource_metadata=...`. Localhost needs no token.
- Settings → Claude lists each person's MCP clients and can revoke them.
