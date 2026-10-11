-- Migration 022: Community fridges and other sharing spots
--
-- A sharing spot is a place: a fridge on the street, a pantry shelf or box
-- (no cold), or a pop-up free table / swap / potluck. Anyone can see what's
-- there; signed-in neighbours add what they dropped off and mark things taken.
-- Pop-ups have optional starts_at / ends_at; after ends_at the spot is "ended"
-- (derived on read, never stored).
--
-- What we refuse to record: who took food and who dropped it off.
-- fridge_items has NO author column and NO taker column. Ever.
-- Care checks may carry a name (by_user_id), and NULL when the volunteer
-- chooses "don't show my name".
--
-- See openspec/changes/feature-community-fridge/design.md

CREATE TABLE IF NOT EXISTS fridges (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'fridge' CHECK (kind IN ('fridge', 'pantry', 'table')),
    place TEXT NOT NULL,
    hours TEXT,
    starts_at TEXT,                       -- optional, for pop-ups (UTC ISO)
    ends_at TEXT,                         -- optional, for pop-ups (UTC ISO)
    accepts TEXT NOT NULL DEFAULT '[]',   -- JSON list of strings
    refuses TEXT NOT NULL DEFAULT '[]',   -- JSON list of strings
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'paused', 'closed')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fridge_keepers (
    fridge_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (fridge_id, user_id),
    FOREIGN KEY (fridge_id) REFERENCES fridges(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_fridge_keepers_user ON fridge_keepers(user_id);

-- No author column. No taker column.
CREATE TABLE IF NOT EXISTS fridge_items (
    id TEXT PRIMARY KEY,
    fridge_id TEXT NOT NULL,
    what TEXT NOT NULL,
    amount TEXT,
    category TEXT NOT NULL CHECK (category IN ('produce', 'bread', 'dairy', 'prepared', 'packaged', 'other', 'goods')),
    tags TEXT NOT NULL DEFAULT '[]',      -- JSON list from a fixed set
    good_until TEXT,                      -- YYYY-MM-DD (UTC); NULL for goods, which never expire
    status TEXT NOT NULL DEFAULT 'in' CHECK (status IN ('in', 'gone', 'cleared')),
    added_at TEXT NOT NULL,
    gone_at TEXT,
    FOREIGN KEY (fridge_id) REFERENCES fridges(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_fridge_items_fridge_status ON fridge_items(fridge_id, status);

CREATE TABLE IF NOT EXISTS fridge_wants (
    id TEXT PRIMARY KEY,
    fridge_id TEXT NOT NULL,
    what TEXT NOT NULL,
    added_at TEXT NOT NULL,
    done_at TEXT,
    FOREIGN KEY (fridge_id) REFERENCES fridges(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_fridge_wants_fridge ON fridge_wants(fridge_id);

CREATE TABLE IF NOT EXISTS fridge_checks (
    id TEXT PRIMARY KEY,
    fridge_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('clean', 'temp', 'cleared_old', 'problem')),
    temp_c REAL,
    note TEXT,
    by_user_id TEXT,                      -- NULL when logged without a name
    at TEXT NOT NULL,
    FOREIGN KEY (fridge_id) REFERENCES fridges(id) ON DELETE CASCADE,
    FOREIGN KEY (by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_fridge_checks_fridge_at ON fridge_checks(fridge_id, at);
