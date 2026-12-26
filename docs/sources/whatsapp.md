---
title: WhatsApp
type: overview
summary: How Watson reads chosen WhatsApp chats through a read-only copy of WhatsApp Desktop's database made by the Watson WhatsApp Copier helper.
tags: sources, whatsapp
status: current
updated: 2026-12-26
---

# WhatsApp

Code: `watson/sources/whatsapp.py` (migration 014), helper in
`deploy/whatsapp-copier/`. Nothing is written to WhatsApp or sent.

## The copy

WhatsApp Desktop (Mac App Store) on the Mac Mini is linked to Awadesh's
WhatsApp Business number. Its database
(`~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/ChatStorage.sqlite`)
is guarded by macOS, so a one-purpose helper is the only thing with Full Disk
Access:

- **Watson WhatsApp Copier** (`deploy/whatsapp-copier/main.swift`, installed by
  `deploy/install-whatsapp-copier.sh`, launchd `com.watson.whatsapp-copier`,
  hourly): when WhatsApp's files changed it snapshots the database (SQLite
  backup API) into `data/whatsapp/ChatStorage.sqlite` (+ `status.json`).
- Watson reads only that copy, read-only.
- The Full Disk Access grant is tied to the ad-hoc build: the installer builds
  once and never rebuilds unless `--rebuild` (then re-tick it in System
  Settings → Privacy & Security → Full Disk Access). Change `main.swift` only
  when there's no other way.

## Chats

Chats are opt-in (Settings → WhatsApp: every chat listed with search). Read
adds a `whatsapp_chats` row from `config.default_since` (2026-11-01); each chat
has a start date, a default project and Stop reading.

## Processing

- One `sources` row (kind `whatsapp`, the owner's). check() marks chats with
  newer messages pending when the snapshot changed.
- `process_pending` sends each chat's next batch (≤ 16k characters, plus 15
  earlier messages as context and the chat's open tasks) to one AI call:
  items with owner me → task (`matching.reconcile`, ref `whatsapp <jid>`),
  other → skipped, unclear → `whatsapp_item` review (Add / Skip); `done`
  closes the chat's open tasks (status forward only).
- Cursor `through` = WhatsApp message date (seconds since 2001).
- Text only; media shows as "[image: caption]" etc.
- The database layout is WhatsApp's own: if it changes, the source shows an
  error and nothing is guessed.
