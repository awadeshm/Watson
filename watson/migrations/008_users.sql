-- Multi-user: people who may use Watson, who did each change, and what is private.
-- Owner rows are filled in at startup from .env (users.seed), since SQL can't read it.
CREATE TABLE users (
  email     TEXT PRIMARY KEY,               -- lower-case; the Cloudflare Access / OAuth identity
  name      TEXT NOT NULL,
  role      TEXT NOT NULL CHECK (role IN ('owner','member')),
  added_at  TEXT NOT NULL
);

-- Who made the change. Automated (watson) changes are recorded under the owner.
-- NULL on rows from before 008 = the owner.
ALTER TABLE activity ADD COLUMN user TEXT;

-- Private projects (each person's Inbox): visible only to `owner`. NULL = shared.
ALTER TABLE projects ADD COLUMN owner TEXT;
ALTER TABLE projects ADD COLUMN is_inbox INTEGER NOT NULL DEFAULT 0;
UPDATE projects SET is_inbox = 1 WHERE key = 'IN';

-- Sources that belong to one person (their Google account). NULL = shared (repos).
ALTER TABLE sources ADD COLUMN owner TEXT;

-- Meeting notes and meetings belong to whoever brought them in; reviews for one person.
ALTER TABLE meeting_notes ADD COLUMN user TEXT;
ALTER TABLE meetings ADD COLUMN owner TEXT;
ALTER TABLE reviews ADD COLUMN user TEXT;
