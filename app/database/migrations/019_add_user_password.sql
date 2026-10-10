-- Migration 019: passwords (openspec/changes/enhancement-secure-auth-system/design.md)
--
-- Login was name-only. password_hash is bcrypt; NULL marks a legacy account
-- created before passwords, which can only set one from a session it holds.

PRAGMA foreign_keys = ON;

ALTER TABLE users ADD COLUMN password_hash TEXT;
ALTER TABLE users ADD COLUMN login_failed_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN login_locked_until TEXT;
ALTER TABLE users ADD COLUMN login_lockouts INTEGER NOT NULL DEFAULT 0;
