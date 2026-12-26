-- Docs: pages per project. Two kinds:
--  * from a repo (source_id + path): the files of its docs/ folder (watson-docs skill),
--    read from the default branch, kept in sync, read-only in Watson;
--  * written in Watson (source_id NULL): editable, nestable (parent_id), with versions.
-- A page in a private Inbox project is private to its owner, like tasks.
CREATE TABLE docs (
  id          INTEGER PRIMARY KEY,
  project_id  INTEGER NOT NULL REFERENCES projects(id),
  source_id   INTEGER REFERENCES sources(id),
  path        TEXT,                              -- repo path, e.g. docs/api/hmac.md
  parent_id   INTEGER REFERENCES docs(id),       -- pages written in Watson only
  position    INTEGER NOT NULL DEFAULT 0,
  title       TEXT NOT NULL,
  type        TEXT,                              -- overview|guide|runbook|reference|spec|decision|notes|index
  summary     TEXT NOT NULL DEFAULT '',
  tags        TEXT NOT NULL DEFAULT '[]',        -- JSON array, lower-case
  status      TEXT NOT NULL DEFAULT 'current',   -- current|draft|outdated|superseded
  updated_on  TEXT,                              -- YYYY-MM-DD: frontmatter `updated`, or the last edit (IST)
  body        TEXT NOT NULL DEFAULT '',          -- Markdown, without frontmatter and title heading
  blob        TEXT,                              -- git blob id (repo docs): unchanged blob = nothing to do
  url         TEXT,                              -- the file on GitHub / GitLab
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL,
  created_by  TEXT,
  updated_by  TEXT,
  deleted_at  TEXT                               -- pages written in Watson: tombstone (restorable)
);
CREATE UNIQUE INDEX docs_source_path ON docs(source_id, path) WHERE source_id IS NOT NULL;
CREATE INDEX docs_project ON docs(project_id);
CREATE INDEX docs_parent ON docs(parent_id);

CREATE TABLE doc_versions (
  id      INTEGER PRIMARY KEY,
  doc_id  INTEGER NOT NULL REFERENCES docs(id),
  at      TEXT NOT NULL,
  user    TEXT,
  title   TEXT NOT NULL,
  body    TEXT NOT NULL
);
CREATE INDEX doc_versions_doc ON doc_versions(doc_id, at);

CREATE VIRTUAL TABLE docs_fts USING fts5(
  title, summary, tags, body, content='docs', content_rowid='id', tokenize='porter unicode61');
CREATE TRIGGER docs_fts_ai AFTER INSERT ON docs BEGIN
  INSERT INTO docs_fts (rowid, title, summary, tags, body) VALUES (new.id, new.title, new.summary, new.tags, new.body);
END;
CREATE TRIGGER docs_fts_ad AFTER DELETE ON docs BEGIN
  INSERT INTO docs_fts (docs_fts, rowid, title, summary, tags, body) VALUES ('delete', old.id, old.title, old.summary, old.tags, old.body);
END;
CREATE TRIGGER docs_fts_au AFTER UPDATE OF title, summary, tags, body ON docs BEGIN
  INSERT INTO docs_fts (docs_fts, rowid, title, summary, tags, body) VALUES ('delete', old.id, old.title, old.summary, old.tags, old.body);
  INSERT INTO docs_fts (rowid, title, summary, tags, body) VALUES (new.id, new.title, new.summary, new.tags, new.body);
END;
