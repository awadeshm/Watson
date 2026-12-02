-- Who a task is assigned to, as its source says (e.g. a sheet's "Assigned to":
-- "Akash", "Awadesh/Sushma"). NULL = not assigned = the task list's person.
-- "Mine" on the board = unassigned or assigned to me (by first name).
ALTER TABLE tasks ADD COLUMN assignee TEXT;
