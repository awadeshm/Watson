-- Project website + logo. url_source: 'me' (set by me; Watson never changes it)
-- or 'watson' (discovered from the repos). icon: file name in data/icons/.
ALTER TABLE projects ADD COLUMN url TEXT;
ALTER TABLE projects ADD COLUMN url_source TEXT;
ALTER TABLE projects ADD COLUMN icon TEXT;
ALTER TABLE projects ADD COLUMN meta_checked_at TEXT;   -- last URL discovery attempt
