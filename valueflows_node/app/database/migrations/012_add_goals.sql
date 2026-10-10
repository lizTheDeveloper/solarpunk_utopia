-- Migration 012: Add first-class goals and the plan->goal link
--
-- GAP-102: the permaculture planner reads unplanned goals from a 'goals'
-- table and plans reference goals via plans.goal_id, but neither existed
-- in the schema, so the planner had no real goal data source.

CREATE TABLE IF NOT EXISTS goals (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    target_completion TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_goals_target_completion ON goals(target_completion) WHERE target_completion IS NOT NULL;

ALTER TABLE plans ADD COLUMN goal_id TEXT;

CREATE INDEX IF NOT EXISTS idx_plans_goal ON plans(goal_id);
