-- Migration 020: canonical account name key
--
-- Names were compared with SQL lower(trim()) in some places and Python
-- normalization in others; the two disagree (ASCII-only lowercasing, inner
-- whitespace, Unicode compatibility forms), so a name could be "taken" by
-- one check and "free" by another. name_key is computed in exactly one place
-- (app/auth/password.py:name_key) and uniqueness is enforced by the index.
-- Legacy rows are backfilled at startup; rows whose key collides with
-- another account keep NULL and cannot log in (ambiguous).

ALTER TABLE users ADD COLUMN name_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_name_key ON users(name_key) WHERE name_key IS NOT NULL;
