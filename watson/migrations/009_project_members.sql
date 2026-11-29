-- Which shared projects each member may see. The owner sees every shared project;
-- members only the ones listed here (plus their own private Inbox).
CREATE TABLE project_members (
  project_id INTEGER NOT NULL REFERENCES projects(id),
  email      TEXT NOT NULL,
  added_at   TEXT NOT NULL,
  PRIMARY KEY (project_id, email)
);
-- Keep what members could see before: every shared project.
INSERT INTO project_members (project_id, email, added_at)
  SELECT p.id, u.email, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
  FROM projects p, users u WHERE u.role = 'member' AND p.owner IS NULL AND p.status != 'archived';
