-- Tags on tasks (dynamic labels like ios / android / web): a JSON array of
-- lower-case tags. Set in Watson (mine once I set them) or from a source
-- (TASKS.md `· tags: ios, web`).
ALTER TABLE tasks ADD COLUMN tags TEXT NOT NULL DEFAULT '[]';
