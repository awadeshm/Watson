---
title: Public access (Cloudflare)
type: reference
summary: "How the board and the MCP server are reached from the internet: the Cloudflare Tunnel, the Access app and its login, and what each hostname serves."
tags: ops, cloudflare, access
status: current
updated: 2026-12-26
---

# Public access (Cloudflare)

Code: `watson/web/auth.py`. Why Cloudflare and not Tailscale: Watson must be
reachable from claude.ai and from phones without a VPN; Tailscale stays admin
access only and Watson never depends on it.

## Tunnel

- Tunnel `watson` (id ee2b1ed8-a595-4107-be7b-46090463f5c7, account SimplifyS
  Digital, zone awade.sh), run by launchd `com.watson.cloudflared`.
- Config, credentials and origin cert live in `data/cloudflared/` (gitignored).
- Both hostnames go to `127.0.0.1:8766`; `web/auth.py` routes by Host.
- Requests carrying Cloudflare headers (`Cf-Ray`, `Cf-Connecting-IP`) are never
  treated as local, whatever their Host.

## watson.awade.sh (board)

- Cloudflare Access app `watson`, team `simplifys.cloudflareaccess.com`,
  reusable policy "Watson users" (the people allowed on the board).
- A new person goes in both the policy and Settings → People
  ([people-and-access.md](people-and-access.md)); they get the board and can
  connect their own Claude (MCP consent page).
- Session 1 week. Login: one-time PIN only (app Login methods: One-time PIN,
  instant authentication, so no provider chooser). A Google IdP can be added
  later without app changes.
- The app re-verifies the `Cf-Access-Jwt-Assertion` JWT (signature via the team
  JWKS, `aud`, `iss`, owner or board-user email). Config in `.env`:
  `WATSON_ACCESS_TEAM_DOMAIN`, `WATSON_ACCESS_AUD`, `WATSON_OWNER_EMAIL` (+
  optional `WATSON_OWNER_NAME`, `WATSON_BOARD_USERS` seed). Missing config =
  nobody gets in.

## watson-mcp.awade.sh (MCP)

Not behind Access. Only `/mcp`, `/.well-known/`, `/oauth/` and `/hooks/` are
served; everything else is 404. The MCP server has its own OAuth
([mcp-server.md](mcp-server.md)).
