-- Calendar events from connected Google accounts: the reference for which
-- meetings happened, so Watson can flag the ones whose notes never arrived.
-- An event in several of my calendars (same iCalUID) is one row per account;
-- views dedupe on ical_uid.
CREATE TABLE calendar_events (
  id           INTEGER PRIMARY KEY,
  source_id    INTEGER NOT NULL REFERENCES sources(id),
  event_id     TEXT NOT NULL,
  ical_uid     TEXT NOT NULL,
  title        TEXT NOT NULL DEFAULT '',
  start_at     TEXT NOT NULL,              -- UTC
  end_at       TEXT NOT NULL,              -- UTC
  date         TEXT NOT NULL,              -- IST YYYY-MM-DD
  start_time   TEXT NOT NULL,              -- IST HH:MM
  attendees    TEXT NOT NULL DEFAULT '[]', -- JSON emails
  organizer    TEXT,
  conference   TEXT,                       -- Meet / Zoom link
  doc_ids      TEXT NOT NULL DEFAULT '[]', -- attached Drive files (Gemini notes)
  meeting_id   INTEGER REFERENCES meetings(id),
  dismissed_at TEXT,                       -- "no notes needed"
  updated_at   TEXT NOT NULL,
  UNIQUE (source_id, event_id)
);
CREATE INDEX calendar_events_date ON calendar_events(date);
CREATE INDEX calendar_events_uid ON calendar_events(ical_uid);
