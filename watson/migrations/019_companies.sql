-- Companies: a level above projects (Kreg, 8apps, SimplifyS). A project belongs to at most one
-- company; a company's members see all its projects (project_members still grants single
-- projects). Company-level work lives in the company's general project. `team` lists people
-- tasks may be assigned to who have no board access (JSON array of names).
CREATE TABLE companies (
  id                  INTEGER PRIMARY KEY,
  key                 TEXT NOT NULL UNIQUE,
  slug                TEXT NOT NULL UNIQUE,
  name                TEXT NOT NULL,
  team                TEXT NOT NULL DEFAULT '[]',
  general_project_id  INTEGER REFERENCES projects(id),
  created_at          TEXT NOT NULL,
  updated_at          TEXT NOT NULL
);

CREATE TABLE company_members (
  company_id  INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  email       TEXT NOT NULL,
  added_at    TEXT NOT NULL,
  PRIMARY KEY (company_id, email)
);

ALTER TABLE projects ADD COLUMN company_id INTEGER REFERENCES companies(id);
CREATE INDEX projects_company ON projects(company_id);
