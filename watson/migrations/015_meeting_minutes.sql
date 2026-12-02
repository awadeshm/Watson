-- Minutes of meeting (MoM) to share: written by the AI from all of a meeting's
-- notes (sources/meetings.py write_minutes), rewritten when more notes arrive
-- unless I edited them (minutes_edited = 1).
ALTER TABLE meetings ADD COLUMN minutes TEXT NOT NULL DEFAULT '';
ALTER TABLE meetings ADD COLUMN minutes_status TEXT NOT NULL DEFAULT '';  -- '' | pending | done | error
ALTER TABLE meetings ADD COLUMN minutes_error TEXT;
ALTER TABLE meetings ADD COLUMN minutes_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE meetings ADD COLUMN minutes_at TEXT;
ALTER TABLE meetings ADD COLUMN minutes_edited INTEGER NOT NULL DEFAULT 0;
-- Meetings of the last two weeks get minutes too.
UPDATE meetings SET minutes_status = 'pending' WHERE date >= date('now', '-14 days');
