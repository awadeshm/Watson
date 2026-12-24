-- New task status 'to_deploy' (finished, waiting to be deployed), between in_progress and done.
-- Only the CHECK constraint changes (no on-disk format change), so the stored schema text is
-- edited in place, as SQLite documents for CHECK changes, instead of rebuilding tasks.
PRAGMA writable_schema = ON;
UPDATE sqlite_schema
   SET sql = replace(sql, '''in_progress'',''blocked''', '''in_progress'',''to_deploy'',''blocked''')
 WHERE type = 'table' AND name = 'tasks';
PRAGMA writable_schema = RESET;
