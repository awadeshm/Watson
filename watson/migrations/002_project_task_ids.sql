-- Project-specific task IDs: <project key>-<number>, e.g. PE-12.
-- Numbers are per project and never reused. tasks.id stays the internal key.

ALTER TABLE projects ADD COLUMN key TEXT;
ALTER TABLE projects ADD COLUMN next_task_number INTEGER NOT NULL DEFAULT 1;
ALTER TABLE tasks ADD COLUMN number INTEGER;

UPDATE projects SET key = upper(substr(replace(slug, '-', ''), 1, 4));

UPDATE tasks SET number = (
  SELECT COUNT(*) FROM tasks t2 WHERE t2.project_id = tasks.project_id AND t2.id <= tasks.id
) WHERE project_id IS NOT NULL;

UPDATE projects SET next_task_number = 1 + COALESCE(
  (SELECT MAX(number) FROM tasks WHERE tasks.project_id = projects.id), 0);

CREATE UNIQUE INDEX projects_key ON projects(key);
CREATE UNIQUE INDEX tasks_project_number ON tasks(project_id, number);

-- Old IDs that still resolve after a task moves project or a project key changes.
CREATE TABLE task_aliases (
  ref        TEXT PRIMARY KEY,               -- e.g. 'PDFE-3'
  task_id    INTEGER NOT NULL REFERENCES tasks(id),
  created_at TEXT NOT NULL
);
