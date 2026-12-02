## In progress

## To do

## Blocked

## Deferred
- [ ] Add and remove people in the Cloudflare Access policy from Watson's Settings · priority: low · reason: Sanchit added by hand; revisit when more people join
  - Today a new person goes in both Settings → People and the Access policy by hand

## Done
- [x] Renew Watson's Claude token (claude setup-token -> CLAUDE_CODE_OAUTH_TOKEN in .env) · reason: cancelled · done: 2026-12-02
  - Replaced by a reminder in Watson Settings → General (steps there, banner 30 days before expiry)
- [x] Add a GitHub push webhook so repo changes sync within seconds · priority: low · done: 2026-12-02
  - Org webhooks on 8apps-co, simplifys-com, SaaSInsights, neo42-co + repo webhook on awadeshm/Watson, added by Watson; covered repos polled hourly
- [x] Give Watson's AI a long-lived Claude token (claude setup-token -> CLAUDE_CODE_OAUTH_TOKEN in .env) before the Mac Mini sign-in ends · priority: urgent · done: 2026-12-02
  - Subscription OAuth token, not an API key; verified with a real AI call
- [x] Hide the Cloudflare login option on the board login page · priority: low · done: 2026-12-02
  - Access app watson → Login methods: only One-time PIN, instant authentication on
- [x] Replace the Task management section in every repo's CLAUDE.md with the pointer to the watson-tasks skill · priority: medium · done: 2026-12-01
  - emailEddie and pdfEddie had full copies; the other repos had none (the global ~/.claude/CLAUDE.md pointer covers them)
- [x] watson-tasks skill installed on the Mac Mini and the laptop; install and refresh notes in skills/README.md · done: 2026-12-01
- [x] Switch the board login from email PIN to Google · priority: low · reason: cancelled · done: 2026-11-29
  - Google Cloud OAuth client (web app), redirect https://simplifys.cloudflareaccess.com/cdn-cgi/access/callback; add Google IdP in Zero Trust
