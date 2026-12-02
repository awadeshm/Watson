-- Tasks from ordinary emails (sources/emailtasks.py): one row per Gmail thread
-- of an account with email tasks turned on (sources.config.email_tasks_since).
CREATE TABLE email_threads (
    id              INTEGER PRIMARY KEY,
    source_id       INTEGER NOT NULL REFERENCES sources(id),
    thread_id       TEXT NOT NULL,
    subject         TEXT NOT NULL DEFAULT '',
    sender          TEXT,
    last_message_id TEXT NOT NULL,
    last_at         TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',   -- pending | done | ignored | error
    result          TEXT NOT NULL DEFAULT '{}',
    task_id         INTEGER REFERENCES tasks(id),
    attempts        INTEGER NOT NULL DEFAULT 0,
    error           TEXT,
    updated_at      TEXT NOT NULL,
    UNIQUE (source_id, thread_id)
);
CREATE INDEX email_threads_status ON email_threads (status);
