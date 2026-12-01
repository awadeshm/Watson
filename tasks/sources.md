## In progress
- [ ] claude.ai routine that sends new Claude Meetings to Watson · priority: high
  - Prompt ready in docs/claude-ai.md (section 3), using the new MCP tool new_meeting_ids; Awadesh creates the scheduled task in claude.ai

## To do

## Blocked

## Deferred
- [ ] Tasks from ordinary emails (requests and to-dos in Gmail, not only meeting notes) · reason: after v1
- [ ] WhatsApp source adapter reading the local Desktop database read-only · reason: after v1

## Done
- [x] Gmail source adapter for several Workspace accounts · done: 2026-11-29
  - Covered by the Google accounts source: several accounts connected in Settings, meeting-notes emails read
- [x] Google accounts source: connect in Settings (read-only Gmail, Drive, Calendar via the email-eddie Cloud project); Gemini docs and meeting emails -> meeting pipeline; calendar flags meetings with missing notes · priority: high · done: 2026-11-29
- [x] Meeting notes as a task source: core pipeline, Meetings page, intake via Claude (MCP) · priority: high · done: 2026-11-29
  - AI extracts action items, owner (me / other / unclear -> Review), project (else Inbox); same meeting from several sources is grouped and deduped
- [x] Google Drive meeting notes source adapter · done: 2026-11-29
  - Covered by the Google accounts source (Gemini notes docs)
- [x] Calendar events link to meetings per instance, not per recurring series · done: 2026-11-30
- [x] Don't open a confirm-task-files review when AI finds no task files in a repo · priority: medium · done: 2026-11-29
  - Seen on Workspace AddOns: 5 reviews asking to confirm an empty file list
