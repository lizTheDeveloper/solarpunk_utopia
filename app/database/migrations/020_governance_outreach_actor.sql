-- GAP-179: Record the real authenticated actor for governance actions.
--
-- The governance API previously ran on stub auth dependencies that
-- returned hardcoded "current-user-id"/"moderator-user-id", so actions
-- could not be attributed to the person who performed them. These
-- columns record the real user id (from the session token) for each
-- moderator action.

ALTER TABLE vote_outreach ADD COLUMN sent_by TEXT;

ALTER TABLE vote_sessions ADD COLUMN extended_by TEXT;
