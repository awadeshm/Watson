-- Subtasks: a task may have a parent task (one level deep, same project).
-- Subtasks are ordinary tasks with their own IDs; the Board shows only parents.
ALTER TABLE tasks ADD COLUMN parent_id INTEGER REFERENCES tasks(id);
CREATE INDEX tasks_parent ON tasks(parent_id);
