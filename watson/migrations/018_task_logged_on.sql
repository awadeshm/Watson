-- The day a task was logged (raised): the meeting's / message's / email's date when the
-- source knows it, else the day Watson or a person added it. IST date, YYYY-MM-DD.
-- A person may change or clear it (user-owned). Backfill: the meeting date for tasks
-- from meetings, else the day the task was created (UTC timestamp shifted to IST).
ALTER TABLE tasks ADD COLUMN logged_on TEXT;
UPDATE tasks SET logged_on = date(created_at, '+5 hours', '+30 minutes');
UPDATE tasks SET logged_on = (
    SELECT m.date FROM sources s JOIN meetings m ON m.source_id = s.id
    WHERE s.id = tasks.source_id AND s.kind = 'meeting' AND m.date IS NOT NULL)
WHERE EXISTS (SELECT 1 FROM sources s JOIN meetings m ON m.source_id = s.id
              WHERE s.id = tasks.source_id AND s.kind = 'meeting' AND m.date IS NOT NULL);
