-- Migration 011: Add commitment parties (provider/receiver)
--
-- GAP-069 / GAP-168: the commitments API accepts provider/receiver and the
-- DELETE endpoint must verify ownership against them, but the table only
-- had agent_id. Add the party columns so commitments record both sides.

ALTER TABLE commitments ADD COLUMN provider_id TEXT;
ALTER TABLE commitments ADD COLUMN receiver_id TEXT;

CREATE INDEX IF NOT EXISTS idx_commitments_provider ON commitments(provider_id);
CREATE INDEX IF NOT EXISTS idx_commitments_receiver ON commitments(receiver_id);
