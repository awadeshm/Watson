-- Watson schema v1. All timestamps are UTC ISO-8601 ('2026-11-28T10:00:00Z');
-- due/planned dates are local (IST) calendar dates ('2026-11-28').

CREATE TABLE projects (
  id          INTEGER PRIMARY KEY,
  slug        TEXT NOT NULL UNIQUE,
  name        TEXT NOT NULL,
  type        TEXT NOT NULL CHECK (type IN ('client','paying','own_product','personal')),
  priority    TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('urgent','high','medium','low')),
  context     TEXT NOT NULL DEFAULT '',   -- deliverables, promised timelines
  status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','archived')),
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);

-- One row per configured source instance. A git repo belongs to one project;
-- future sources (a Gmail account, a WhatsApp DB) have project_id NULL and the
-- AI layer assigns each item to a project.
CREATE TABLE sources (
  id              INTEGER PRIMARY KEY,
  kind            TEXT NOT NULL,            -- adapter name: 'git' (later 'gmail','gdrive','whatsapp')
  locator         TEXT NOT NULL,            -- adapter address, e.g. 'github.com/8apps-co/pdfEddie'
  name            TEXT NOT NULL,
  project_id      INTEGER REFERENCES projects(id),
  config          TEXT NOT NULL DEFAULT '{}', -- JSON: adapter settings, incl. my confirmed task files
  state           TEXT NOT NULL DEFAULT '{}', -- JSON: adapter cursor (last commit, content hash)
  enabled         INTEGER NOT NULL DEFAULT 1,
  last_run_at     TEXT,
  last_success_at TEXT,
  last_error      TEXT,                     -- NULL when the last run succeeded
  created_at      TEXT NOT NULL,
  UNIQUE (kind, locator, project_id)
);

CREATE TABLE tasks (
  id                  INTEGER PRIMARY KEY,   -- Watson ID, shown as W-<id>
  project_id          INTEGER REFERENCES projects(id),
  title               TEXT NOT NULL,
  status              TEXT NOT NULL DEFAULT 'todo'
                      CHECK (status IN ('todo','in_progress','blocked','deferred','done','archived')),
  priority            TEXT CHECK (priority IN ('urgent','high','medium','low')),
  due_date            TEXT,
  planned_date        TEXT,                  -- when I plan to work on it (Today / This week)
  blocked_reason      TEXT,                  -- blocked-by / deferral reason
  effort_hours        REAL,
  details             TEXT NOT NULL DEFAULT '', -- description from the source (Watson-owned)
  notes               TEXT NOT NULL DEFAULT '', -- my notes (never written by Watson)
  source_id           INTEGER REFERENCES sources(id), -- primary source; NULL for manual tasks
  source_url          TEXT,
  auto_detected       INTEGER NOT NULL DEFAULT 0,
  removed_from_source INTEGER NOT NULL DEFAULT 0,
  user_fields         TEXT NOT NULL DEFAULT '[]', -- JSON list of fields I have set (ownership)
  first_seen_at       TEXT NOT NULL,
  last_seen_at        TEXT NOT NULL,
  completed_at        TEXT,
  created_at          TEXT NOT NULL,
  updated_at          TEXT NOT NULL
);
CREATE INDEX tasks_project ON tasks(project_id, status);
CREATE INDEX tasks_due ON tasks(due_date);

-- ID mapping: where each Watson task appears in each source. Sources like
-- TASKS.md have no IDs, so matching across scans uses the fingerprint first
-- and AI matching when wording changes.
CREATE TABLE task_links (
  id             INTEGER PRIMARY KEY,
  task_id        INTEGER NOT NULL REFERENCES tasks(id),
  source_id      INTEGER NOT NULL REFERENCES sources(id),
  ref            TEXT NOT NULL,             -- location in the source, e.g. 'tasks/apple.md'
  source_title   TEXT NOT NULL,             -- title as it last appeared in the source
  source_status  TEXT,
  fingerprint    TEXT NOT NULL,             -- hash of the normalized title
  raw            TEXT NOT NULL DEFAULT '{}', -- JSON of the parsed item
  url            TEXT,
  present        INTEGER NOT NULL DEFAULT 1,
  first_seen_at  TEXT NOT NULL,
  last_seen_at   TEXT NOT NULL,
  UNIQUE (task_id, source_id)
);
CREATE INDEX task_links_source ON task_links(source_id, fingerprint);

CREATE TABLE runs (
  id          INTEGER PRIMARY KEY,
  kind        TEXT NOT NULL,                -- 'sync', 'ai', 'service'
  source_id   INTEGER REFERENCES sources(id),
  trigger     TEXT,                         -- 'schedule', 'manual', 'webhook'
  started_at  TEXT NOT NULL,
  finished_at TEXT,
  status      TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running','ok','skipped','error')),
  summary     TEXT,
  error       TEXT
);

-- Raw source snapshots, stored only when the content hash changes.
CREATE TABLE snapshots (
  id           INTEGER PRIMARY KEY,
  source_id    INTEGER NOT NULL REFERENCES sources(id),
  run_id       INTEGER REFERENCES runs(id),
  taken_at     TEXT NOT NULL,
  revision     TEXT,                        -- e.g. git commit sha
  content_hash TEXT NOT NULL,
  payload      TEXT NOT NULL                -- JSON, adapter-specific ({path: content} for git)
);
CREATE INDEX snapshots_source ON snapshots(source_id, taken_at);

-- Who changed what. actor is 'me' (board, chat, CLI on my behalf) or 'watson'.
CREATE TABLE activity (
  id        INTEGER PRIMARY KEY,
  at        TEXT NOT NULL,
  actor     TEXT NOT NULL CHECK (actor IN ('me','watson')),
  via       TEXT NOT NULL,                  -- 'board', 'mcp', 'cli', 'git', ...
  entity    TEXT NOT NULL,                  -- 'task', 'project', 'source', 'review'
  entity_id INTEGER NOT NULL,
  action    TEXT NOT NULL,
  changes   TEXT NOT NULL DEFAULT '{}',     -- JSON {field: [old, new]}
  run_id    INTEGER REFERENCES runs(id),
  note      TEXT
);
CREATE INDEX activity_entity ON activity(entity, entity_id);

-- Needs review queue: things Watson won't decide alone.
CREATE TABLE reviews (
  id          INTEGER PRIMARY KEY,
  kind        TEXT NOT NULL,                -- 'removed_from_source', 'confirm_task_files', 'possible_duplicate'
  task_id     INTEGER REFERENCES tasks(id),
  source_id   INTEGER REFERENCES sources(id),
  payload     TEXT NOT NULL DEFAULT '{}',
  status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
  resolution  TEXT,
  created_at  TEXT NOT NULL,
  resolved_at TEXT
);
CREATE INDEX reviews_open ON reviews(status, kind);
