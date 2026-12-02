-- WhatsApp chats Watson reads (sources/whatsapp.py): one row per chat I turned on
-- in Settings → WhatsApp. `through` is the WhatsApp message date (seconds since
-- 2001-01-01, as WhatsApp stores it) of the last message already processed.
CREATE TABLE whatsapp_chats (
    id          INTEGER PRIMARY KEY,
    source_id   INTEGER NOT NULL REFERENCES sources(id),
    jid         TEXT NOT NULL,
    name        TEXT NOT NULL DEFAULT '',
    is_group    INTEGER NOT NULL DEFAULT 0,
    enabled     INTEGER NOT NULL DEFAULT 1,
    since       TEXT NOT NULL,                      -- YYYY-MM-DD (IST); earlier messages are never read
    project_id  INTEGER REFERENCES projects(id),    -- default project for this chat's tasks
    through     REAL,
    status      TEXT NOT NULL DEFAULT 'pending',    -- pending | idle | error
    attempts    INTEGER NOT NULL DEFAULT 0,
    error       TEXT,
    messages    INTEGER NOT NULL DEFAULT 0,         -- messages read so far
    last_summary TEXT,
    updated_at  TEXT NOT NULL,
    UNIQUE (source_id, jid)
);
CREATE INDEX whatsapp_chats_status ON whatsapp_chats (status);
