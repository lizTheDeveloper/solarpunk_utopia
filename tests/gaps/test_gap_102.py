"""
GAP-102: PermaculturePlanner has no working goal data source.

PermaculturePlanner._get_unplanned_goals referenced ``self.vf``, which
BaseAgent never assigns (it only sets db_client/bundle_publisher/
llm_client) — so ``analyze()`` raised
``AttributeError: 'PermaculturePlanner' object has no attribute 'vf'``
before its try block; the agent IS registered and scheduled
(agent_scheduler.py), so BaseAgent.run() swallowed the error and the
agent silently never produced a proposal.  Even with a wired client
there was no data to query: the VF schema has no 'goals' table, no
migration adds one, and VFClient has no goal queries — the planner's
own comment admitted "goals table doesn't exist yet in VF schema".

Acceptance (from triage):
- Create a temporary ValueFlows SQLite DB (tmp_path) with a 'goals'
  table (id, name, description, target_completion) containing one
  unplanned goal and a 'plans' table with no matching row; construct
  PermaculturePlanner wired to that DB; assert
  ``planner.analyze()`` returns exactly one Proposal with
  proposal_type SEASONAL_PLAN whose data['goal_id'] equals the seeded
  goal id.
- (root cause) Fails today with AttributeError: no attribute 'vf'.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.agents.framework import ProposalType
from app.agents.permaculture_planner import PermaculturePlanner
from app.clients.vf_client import VFClient

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
VF_DATABASE_DIR = REPO_ROOT / "valueflows_node" / "app" / "database"
VF_SCHEMA_SQL = VF_DATABASE_DIR / "vf_schema.sql"
VF_MIGRATIONS_DIR = VF_DATABASE_DIR / "migrations"

GOAL_ID = "goal-food-forest"
PLANNED_GOAL_ID = "goal-tool-shed"
PLAN_ID = "plan-tool-shed"


def _init_vf_db(db_path: str) -> None:
    """Create the ValueFlows schema in a fresh temp database (schema +
    every migration, mirroring the node's initialize_schema)."""
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(VF_SCHEMA_SQL.read_text())
        if VF_MIGRATIONS_DIR.exists():
            for migration in sorted(VF_MIGRATIONS_DIR.glob("*.sql")):
                try:
                    conn.executescript(migration.read_text())
                except sqlite3.OperationalError as e:
                    if "already exists" not in str(e) and "duplicate column" not in str(e):
                        raise
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def vf_db(tmp_path):
    """VF DB with one unplanned goal and one goal that already has a
    plan referencing it."""
    db_path = tmp_path / "valueflows_gap102.db"
    _init_vf_db(str(db_path))

    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(db_path)
    try:
        # The goals table is created by the VF schema (post-fix) or by
        # this identical DDL (pre-fix).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS goals (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT,
                target_completion TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO goals (id, name, description, target_completion, created_at) "
            "VALUES (?, 'Food Forest', 'Build a food forest', ?, ?)",
            (GOAL_ID, "2026-12-31T00:00:00", now),
        )
        conn.execute(
            "INSERT INTO goals (id, name, description, target_completion, created_at) "
            "VALUES (?, 'Tool Shed', 'Build a tool shed', ?, ?)",
            (PLANNED_GOAL_ID, "2026-11-30T00:00:00", now),
        )
        conn.execute(
            "INSERT INTO plans (id, name, status, created_at) "
            "VALUES (?, 'Tool Shed Plan', 'active', ?)",
            (PLAN_ID, now),
        )
        # Link the second goal to its plan when the schema has the link
        # column (pre-fix it does not, and the fixture must still work).
        plan_cols = {r[1] for r in conn.execute("PRAGMA table_info(plans)")}
        if "goal_id" in plan_cols:
            conn.execute(
                "UPDATE plans SET goal_id = ? WHERE id = ?",
                (PLANNED_GOAL_ID, PLAN_ID),
            )
        conn.commit()
    finally:
        conn.close()
    return str(db_path)


@pytest.mark.asyncio
async def test_analyze_returns_seasonal_plan_for_unplanned_goal(vf_db):
    """Root-cause check: analyze() must read goals from the real DB via
    the injected client — today it raises AttributeError (no attribute
    'vf') before the try block."""
    planner = PermaculturePlanner(db_client=VFClient(vf_db))

    proposals = await planner.analyze()

    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.proposal_type == ProposalType.SEASONAL_PLAN
    assert proposal.data["goal_id"] == GOAL_ID
    # The proposal is a real permaculture plan, not an empty shell.
    assert isinstance(proposal.data["processes"], list)
    assert len(proposal.data["processes"]) > 0


@pytest.mark.asyncio
async def test_analyze_skips_goal_that_already_has_a_plan(vf_db):
    """A goal that a plan already references is not 'unplanned' and must
    not get a second proposal."""
    planner = PermaculturePlanner(db_client=VFClient(vf_db))

    proposals = await planner.analyze()

    goal_ids = {p.data["goal_id"] for p in proposals}
    assert PLANNED_GOAL_ID not in goal_ids


@pytest.mark.asyncio
async def test_analyze_on_db_without_goals_table_returns_honest_empty(tmp_path):
    """A pre-migration database (no goals table) is honest emptiness:
    analyze() returns [] — no crash, and no fabricated goals."""
    db_path = tmp_path / "legacy_valueflows.db"
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE plans ("
            "  id TEXT PRIMARY KEY, name TEXT NOT NULL,"
            "  status TEXT NOT NULL DEFAULT 'draft', created_at TEXT NOT NULL"
            ")"
        )
        conn.execute(
            "INSERT INTO plans (id, name, status, created_at) "
            "VALUES ('plan-x', 'Some Plan', 'active', ?)",
            (now,),
        )
        conn.commit()
    finally:
        conn.close()

    planner = PermaculturePlanner(db_client=VFClient(str(db_path)))

    proposals = await planner.analyze()

    assert proposals == []


@pytest.mark.asyncio
async def test_get_unplanned_goals_client_method(vf_db):
    """VFClient exposes the goal query the planner relies on."""
    client = VFClient(vf_db)
    try:
        unplanned = await client.get_unplanned_goals()
        assert [g["id"] for g in unplanned] == [GOAL_ID]

        all_goals = await client.get_goals()
        assert {g["id"] for g in all_goals} == {GOAL_ID, PLANNED_GOAL_ID}
    finally:
        client.close()
