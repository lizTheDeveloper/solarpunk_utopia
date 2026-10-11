-- Migration 020: peer node registry (GAP-164 / GAP-178)
--
-- /sync/* is node-to-node DTN sync. Peers prove their node identity by
-- signing requests with their Ed25519 key; trust for audience
-- enforcement comes from the local operator's record of the peer here,
-- never from caller-supplied query parameters.
--
-- peer_nonces gives signed requests replay protection within the
-- signature time window.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS peers (
    peer_id TEXT PRIMARY KEY,
    public_key TEXT NOT NULL,
    trust_score REAL NOT NULL DEFAULT 0.5,
    is_local INTEGER NOT NULL DEFAULT 0,
    registered_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_peers_trust_score ON peers(trust_score);

CREATE TABLE IF NOT EXISTS peer_nonces (
    nonce TEXT PRIMARY KEY,
    peer_id TEXT NOT NULL,
    used_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_peer_nonces_used_at ON peer_nonces(used_at);
