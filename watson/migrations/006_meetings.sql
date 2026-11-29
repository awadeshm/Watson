-- Meeting notes as a task source. One meetings row per real meeting; every copy
-- of its notes (Gemini doc, Claude Meetings, an email, pasted text) is a
-- meeting_notes row attached to it. Each meeting also gets a push-based sources
-- row (kind 'meeting') so its tasks link and dedup like any other source.
CREATE TABLE meetings (
  id          INTEGER PRIMARY KEY,
  title       TEXT NOT NULL DEFAULT '',
  date        TEXT,                       -- YYYY-MM-DD (IST)
  start_time  TEXT,                       -- HH:MM (IST)
  attendees   TEXT NOT NULL DEFAULT '[]', -- JSON list of names/emails
  summary     TEXT NOT NULL DEFAULT '',
  source_id   INTEGER REFERENCES sources(id),
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);
CREATE INDEX meetings_date ON meetings(date);

CREATE TABLE meeting_notes (
  id           INTEGER PRIMARY KEY,
  meeting_id   INTEGER REFERENCES meetings(id),
  channel      TEXT NOT NULL,             -- gemini | claude | email | manual
  account      TEXT,                      -- which inbox / Drive it came from
  external_id  TEXT,                      -- doc id, message id, Claude meeting id
  title        TEXT NOT NULL DEFAULT '',
  started_at   TEXT,                      -- as the channel reports it
  sender       TEXT,
  content      TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending','done','ignored','error')),
  error        TEXT,
  attempts     INTEGER NOT NULL DEFAULT 0,
  result       TEXT NOT NULL DEFAULT '{}', -- what the AI extracted (incl. others' items)
  received_at  TEXT NOT NULL,
  processed_at TEXT,
  UNIQUE (channel, external_id)
);
CREATE INDEX meeting_notes_hash ON meeting_notes(content_hash);
CREATE INDEX meeting_notes_status ON meeting_notes(status);
