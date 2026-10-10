-- Migration 018: Add per-user PIN for auto-lock re-authentication (GAP-108, SAFETY-05)
--
-- The app auto-locks after 120 seconds of inactivity. Unlocking (and
-- performing sensitive actions after a lock) requires the user's PIN,
-- verified server-side. Only a salted PBKDF2 hash is stored, never the
-- raw PIN.

PRAGMA foreign_keys = ON;

ALTER TABLE users ADD COLUMN pin_hash TEXT;
