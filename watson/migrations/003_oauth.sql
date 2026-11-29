-- OAuth 2.1 for the remote MCP connector (claude.ai). Only hashes of codes and
-- tokens are stored.
CREATE TABLE oauth_clients (
  client_id     TEXT PRIMARY KEY,
  client_name   TEXT NOT NULL DEFAULT '',
  redirect_uris TEXT NOT NULL,            -- JSON list
  created_at    TEXT NOT NULL,
  last_used_at  TEXT
);

CREATE TABLE oauth_codes (
  code_hash      TEXT PRIMARY KEY,
  client_id      TEXT NOT NULL REFERENCES oauth_clients(client_id),
  redirect_uri   TEXT NOT NULL,
  code_challenge TEXT NOT NULL,
  scope          TEXT NOT NULL DEFAULT '',
  resource       TEXT,
  email          TEXT NOT NULL,
  created_at     TEXT NOT NULL,
  expires_at     TEXT NOT NULL,
  used_at        TEXT
);

CREATE TABLE oauth_tokens (
  token_hash   TEXT PRIMARY KEY,
  kind         TEXT NOT NULL CHECK (kind IN ('access', 'refresh')),
  family       TEXT NOT NULL,             -- one grant; refresh rotation stays in the family
  client_id    TEXT NOT NULL REFERENCES oauth_clients(client_id),
  email        TEXT NOT NULL,
  scope        TEXT NOT NULL DEFAULT '',
  created_at   TEXT NOT NULL,
  expires_at   TEXT NOT NULL,
  revoked_at   TEXT,
  last_used_at TEXT
);
CREATE INDEX oauth_tokens_family ON oauth_tokens(family);
