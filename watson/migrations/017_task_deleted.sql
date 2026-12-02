-- Tasks I delete (board, MCP): hidden everywhere, but the row and its source links
-- stay as a tombstone so the sheet / repo / chat it came from doesn't bring it back.
ALTER TABLE tasks ADD COLUMN deleted_at TEXT;
CREATE INDEX tasks_deleted ON tasks (deleted_at);
