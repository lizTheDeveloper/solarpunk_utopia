-- Migration 019: structured detail columns for care outreach notes
--
-- The CareOutreachRepository writes note metadata (needs identified,
-- resources connected, observed sentiment) that migration 017's
-- outreach_notes table had no columns for, and it read/wrote a
-- `timestamp` column that does not exist in the migrated schema
-- (017 uses `created_at`). This migration adds the missing detail
-- columns so the repository works against the migrated database.

PRAGMA foreign_keys = ON;

ALTER TABLE outreach_notes ADD COLUMN needs_identified TEXT;
ALTER TABLE outreach_notes ADD COLUMN resources_connected TEXT;
ALTER TABLE outreach_notes ADD COLUMN sentiment TEXT;
