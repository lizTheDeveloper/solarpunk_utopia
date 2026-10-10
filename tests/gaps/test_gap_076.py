"""
GAP-076: Education Pathfinder uses mock commitments and mock user skills
instead of VF database queries.

app/agents/education_pathfinder.py::_get_upcoming_commitments() unconditionally
returned hardcoded mock commitments ('commit:bob-hive-inspection',
'commit:eve-grafting') and ::_get_user_skills() returned a hardcoded dict of
bob/eve/alice skills, ignoring db_client entirely.  VFClient.get_commitments
existed but was never called from this agent, and no skills store existed at
all in the ValueFlows schema.

Acceptance (from triage):
- Construct EducationPathfinder with a VFClient backed by a temp SQLite DB.
- (1) Insert one commitment row with a unique id ('commit:test-123') into the
  commitments table; await _get_upcoming_commitments(); assert a result with
  id 'commit:test-123' is returned AND 'commit:bob-hive-inspection' and
  'commit:eve-grafting' are absent.
- (2) Insert skill records for user 'newuser' into the skills store;
  await _get_user_skills('newuser'); assert the returned set equals the
  DB-inserted skills and does not equal any of the hardcoded bob/eve/alice
  sets.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agents.education_pathfinder import EducationPathfinder
from app.clients.vf_client import VFClient

REPO_ROOT = Path(__file__).resolve().parents[2]
VF_DATABASE_DIR = REPO_ROOT / "valueflows_node" / "app" / "database"
VF_SCHEMA_SQL = VF_DATABASE_DIR / "vf_schema.sql"
VF_MIGRATIONS_DIR = VF_DATABASE_DIR / "migrations"

AGENT_ID = "agent-gap076"
AGENT_NAME = "Gap User"
COMMITMENT_ID = "commit:test-123"
NEWUSER = "newuser"
NEWUSER_SKILLS = {"mushroom_farming", "fermentation"}

HARDCODED_SKILL_SETS = [
    {"gardening", "composting"},
    {"gardening", "permaculture", "cooking"},
    {"beekeeping", "herbalism", "foraging"},
]


def _init_vf_db(db_path: str) -> None:
    """Create the ValueFlows schema + all migrations in a fresh temp DB."""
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


def _seed_vf_data(db_path: str) -> None:
    """Seed one agent with one upcoming commitment, and one user with skills."""
    now = datetime.now(timezone.utc)
    created = now.isoformat()
    due = (now + timedelta(days=7)).isoformat()

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO agents (id, name, agent_type, created_at) VALUES (?, ?, 'person', ?)",
            (AGENT_ID, AGENT_NAME, created),
        )
        conn.execute(
            "INSERT INTO agents (id, name, agent_type, created_at) VALUES (?, ?, 'person', ?)",
            (NEWUSER, "New User", created),
        )
        conn.execute(
            "INSERT INTO commitments "
            "(id, agent_id, action, due_date, status, created_at) "
            "VALUES (?, ?, 'hive inspection', ?, 'accepted', ?)",
            (COMMITMENT_ID, AGENT_ID, due, created),
        )
        for skill in sorted(NEWUSER_SKILLS):
            conn.execute(
                "INSERT INTO agent_skills (agent_id, skill, created_at) VALUES (?, ?, ?)",
                (NEWUSER, skill, created),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def pathfinder(tmp_path):
    db_path = tmp_path / "vf_gap076.db"
    _init_vf_db(str(db_path))
    _seed_vf_data(str(db_path))
    client = VFClient(db_path=str(db_path))
    agent = EducationPathfinder(db_client=client)
    yield agent
    client.close()


async def test_get_upcoming_commitments_returns_db_commitment(pathfinder):
    """Commitments come from the VF database, not hardcoded mock rows."""
    commitments = await pathfinder._get_upcoming_commitments()

    ids = [c["id"] for c in commitments]
    assert COMMITMENT_ID in ids
    assert "commit:bob-hive-inspection" not in ids
    assert "commit:eve-grafting" not in ids

    row = next(c for c in commitments if c["id"] == COMMITMENT_ID)
    # Denormalized fields come from the seeded rows
    assert row["user_id"] == AGENT_ID
    assert row["user_name"] == AGENT_NAME
    assert row["scheduled_date"] is not None


async def test_get_user_skills_returns_db_skills(pathfinder):
    """Skills come from the DB skills store, not the hardcoded bob/eve/alice dict."""
    skills = await pathfinder._get_user_skills(NEWUSER)

    assert skills == NEWUSER_SKILLS
    for hardcoded in HARDCODED_SKILL_SETS:
        assert skills != hardcoded


async def test_get_user_skills_unknown_user_is_empty(pathfinder):
    """A user with no recorded skills gets an honest empty set, not mock data."""
    assert await pathfinder._get_user_skills("nobody-here") == set()
