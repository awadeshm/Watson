-- Done tasks imported from repos got the import time as completed_at. Use the
-- `· done: YYYY-MM-DD` the task file recorded instead (it drives auto-archive).
UPDATE tasks SET completed_at = (
  SELECT json_extract(l.raw, '$.meta.done') || 'T12:00:00Z' FROM task_links l
  WHERE l.task_id = tasks.id
    AND json_extract(l.raw, '$.meta.done') GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
  ORDER BY l.id LIMIT 1)
WHERE status = 'done' AND EXISTS (
  SELECT 1 FROM task_links l WHERE l.task_id = tasks.id
    AND json_extract(l.raw, '$.meta.done') GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]');
