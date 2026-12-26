---
title: Google accounts and calendar
type: overview
summary: Connecting Google accounts (OAuth client, scopes, Keychain), what each account's check reads, and how calendar events are tied to meetings.
tags: sources, google, calendar
status: current
updated: 2026-12-26
---

# Google accounts and calendar

Code: `watson/sources/google.py`, `watson/sources/calendar.py`.

## Connecting

- Connected once per account in Settings → Google (connect, reconnect,
  disconnect).
- OAuth web client "Watson" in the email-eddie Cloud project, published
  unverified. Scopes: `gmail.readonly`, `drive.readonly`, `calendar.readonly`.
- Refresh tokens live in the Keychain as `watson-google-<email>`; the client
  secret as `watson-google-client-secret`; read via `/usr/bin/security`.
- Each account is a `google` source, owned by the person who connected it
  (`sources.owner`).
- Each account can have a default company ([people-and-access.md](../people-and-access.md#companies)).

## What a check does

- Ingests new Gemini notes docs and meeting-notes emails into the meeting
  pipeline ([meetings.md](meetings.md)). It returns no snapshot.
- Refreshes the last 14 days of calendar events into `calendar_events`.
- With email tasks on, lists new inbox mail ([email-tasks.md](email-tasks.md)).

## Quota

Gmail's per-user quota (6,000 units / min in the email-eddie project, lowered
from 15,000 by Google) is shared by every app of the email-eddie Cloud project
(EmailEddie too). A quota 403 / 429 raises `SourceBusy`: the run is skipped and
retried next pass, and only becomes a source error after 2 h without a good
sync (`sync.BUSY_GRACE`).

## Calendar

- `calendar.link` (each scheduler pass) ties event instances (iCalUID + start;
  recurring instances share the iCalUID) to meetings, one instance per meeting:
  the attached Gemini doc within a day, else the same day + start within 1 h +
  a similar title or shared attendees.
- `calendar.missing_notes` = past meetings with no notes: a Today card and MCP
  get_open_work, dismissable as "no notes needed".
