-- Migration 012: Add agent skills store
--
-- GAP-076: The education pathfinder needs the skills a member actually has
-- to compute learning gaps. The ValueFlows schema had no skills store, so
-- the agent fell back to a hardcoded bob/eve/alice dict. Record skills per
-- agent here, keyed by the same agent ids used in commitments.

CREATE TABLE IF NOT EXISTS agent_skills (
    agent_id TEXT NOT NULL,
    skill TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (agent_id, skill),
    FOREIGN KEY (agent_id) REFERENCES agents(id)
);

CREATE INDEX IF NOT EXISTS idx_agent_skills_skill ON agent_skills(skill);
