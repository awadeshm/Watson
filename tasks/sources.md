## In progress
- [ ] Google accounts source: connect in Settings (read-only Gmail, Drive, Calendar via the email-eddie Cloud project); Gemini docs and meeting emails -> meeting pipeline; calendar flags meetings with missing notes · priority: high
- [ ] Meeting notes as a task source: core pipeline, Meetings page, intake via Claude (MCP) · priority: high
  - AI extracts action items, owner (me / other / unclear -> Review), project (else Inbox); same meeting from several sources is grouped and deduped

## To do
- [ ] claude.ai routine that sends new Claude Meetings to Watson · priority: high

## Blocked

## Deferred
- [ ] Gmail source adapter for several Workspace accounts · reason: after v1
- [ ] Google Drive meeting notes source adapter · reason: after v1
- [ ] WhatsApp source adapter reading the local Desktop database read-only · reason: after v1

## Done
- [x] Don't open a confirm-task-files review when AI finds no task files in a repo · priority: medium · done: 2026-11-29
  - Seen on Workspace AddOns: 5 reviews asking to confirm an empty file list
