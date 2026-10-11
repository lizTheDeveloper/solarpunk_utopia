-- Matches reference one listing at a time: a one-tap response ("I'd like
-- this" / "I can help") creates a match between two people from a single
-- listing, so offer_id and need_id must be nullable (exactly one is set).
-- SQLite cannot relax NOT NULL in place; rebuild the table.

CREATE TABLE IF NOT EXISTS _matches_rebuild (
    id TEXT PRIMARY KEY,
    offer_id TEXT,
    need_id TEXT,
    provider_id TEXT NOT NULL,
    receiver_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'suggested' CHECK(status IN ('suggested', 'accepted', 'rejected', 'expired')),
    provider_approved INTEGER NOT NULL DEFAULT 0,
    receiver_approved INTEGER NOT NULL DEFAULT 0,
    provider_approved_at TEXT,
    receiver_approved_at TEXT,
    match_score REAL,  -- 0.0-1.0
    match_reason TEXT,
    proposed_quantity REAL,
    proposed_unit TEXT,
    community_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    author TEXT,
    signature TEXT,
    FOREIGN KEY (offer_id) REFERENCES listings(id),
    FOREIGN KEY (need_id) REFERENCES listings(id),
    FOREIGN KEY (provider_id) REFERENCES agents(id),
    FOREIGN KEY (receiver_id) REFERENCES agents(id)
);

INSERT INTO _matches_rebuild (
    id, offer_id, need_id, provider_id, receiver_id, status,
    provider_approved, receiver_approved, provider_approved_at, receiver_approved_at,
    match_score, match_reason, proposed_quantity, proposed_unit,
    community_id, created_at, updated_at, author, signature
)
SELECT
    id, offer_id, need_id, provider_id, receiver_id, status,
    provider_approved, receiver_approved, provider_approved_at, receiver_approved_at,
    match_score, match_reason, proposed_quantity, proposed_unit,
    community_id, created_at, updated_at, author, signature
FROM matches;

-- Preserve exchange -> match links across the rebuild (FK blocks DROP
-- while child rows reference the parent).
CREATE TABLE IF NOT EXISTS _exchange_match_links (
    exchange_id TEXT PRIMARY KEY,
    match_id TEXT
);

INSERT INTO _exchange_match_links (exchange_id, match_id)
SELECT e.id, e.match_id
FROM exchanges e
WHERE e.match_id IN (SELECT id FROM matches);

UPDATE exchanges SET match_id = NULL
WHERE match_id IN (SELECT id FROM matches);

DROP TABLE matches;

ALTER TABLE _matches_rebuild RENAME TO matches;

UPDATE exchanges
SET match_id = (
    SELECT l.match_id FROM _exchange_match_links l WHERE l.exchange_id = exchanges.id
);

DROP TABLE _exchange_match_links;

CREATE INDEX IF NOT EXISTS idx_matches_offer ON matches(offer_id);
CREATE INDEX IF NOT EXISTS idx_matches_need ON matches(need_id);
CREATE INDEX IF NOT EXISTS idx_matches_provider ON matches(provider_id);
CREATE INDEX IF NOT EXISTS idx_matches_receiver ON matches(receiver_id);
CREATE INDEX IF NOT EXISTS idx_matches_status ON matches(status);
CREATE INDEX IF NOT EXISTS idx_matches_community ON matches(community_id);
