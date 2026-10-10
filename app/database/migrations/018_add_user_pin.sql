-- Migration 018: Add per-user PIN for auto-lock re-authentication (GAP-108, SAFETY-05)
--
-- The app auto-locks after 120 seconds of inactivity. Unlocking (and
-- performing sensitive actions after a lock) requires the user's PIN,
-- verified server-side. Only a salted PBKDF2 hash is stored, never the
-- raw PIN.

PRAGMA foreign_keys = ON;

ALTER TABLE users ADD COLUMN pin_hash TEXT;

-- Consecutive wrong-PIN count. After MAX_PIN_ATTEMPTS failures every session
-- for the user is revoked (full re-login), so a 4-digit PIN cannot be
-- brute-forced through a stolen unlocked session.
ALTER TABLE users ADD COLUMN pin_failed_attempts INTEGER NOT NULL DEFAULT 0;

-- When the PIN lockout expires (ISO-8601 UTC). A timed lockout bounds
-- brute force without letting anyone lock a person out permanently.
ALTER TABLE users ADD COLUMN pin_locked_until TEXT;

-- How many lockouts in a row (no correct PIN in between). Each lockout is
-- twice as long as the last, capped at 24h, so a short PIN cannot be worked
-- through 5 guesses per window.
ALTER TABLE users ADD COLUMN pin_lockouts INTEGER NOT NULL DEFAULT 0;
