"""
GAP-132: Saboteur conversion - fraud/sabotage detection never triggers
care outreach.

The archived proposal (openspec/archive/2025-12-20-workshop-preparation/
saboteur-conversion/proposal.md) requires: "When someone is flagged, they
don't get banned. They get a friend."  The CareVolunteer model and the
OutreachAssignment system exist, but no detection code path ever called
CareOutreachService - only the manual POST /api/care/flag and
POST /api/care/infiltrator endpoints did.  The counter-power agent's
saboteur detector returned a hardcoded 'user:blocker' and only emitted a
Proposal warning.

Acceptance (from triage):
- Seed a db_client whose voting data shows user 'mallory' blocking >70% of
  proposals, run CounterPowerAgent.analyze() with a CareOutreachService
  injected, then assert outreach_repo.get_assignment_for_user('mallory')
  is not None and assignment.status == OutreachStatus.ACTIVE, and no
  duplicate is created on re-run.
- PASSES once the detection path calls
  service.flag_for_outreach(user_id, reason=...).
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agents.counter_power import CounterPowerAgent
from app.clients.vf_client import VFClient
from app.database.care_outreach_repository import CareOutreachRepository
from app.database.vouch_repository import VouchRepository
from app.models.care_outreach import OutreachStatus
from app.services.care_outreach_service import CareOutreachService
from app.services.web_of_trust_service import WebOfTrustService

REPO_ROOT = Path(__file__).resolve().parents[2]
VF_DATABASE_DIR = REPO_ROOT / "valueflows_node" / "app" / "database"
VF_SCHEMA_SQL = VF_DATABASE_DIR / "vf_schema.sql"
VF_MIGRATIONS_DIR = VF_DATABASE_DIR / "migrations"
MAIN_MIGRATIONS_DIR = REPO_ROOT / "app" / "database" / "migrations"
GOVERNANCE_MIGRATION = MAIN_MIGRATIONS_DIR / "004_governance_silence_weight.sql"

SABOTEUR = "mallory"
BENIGN = "grace"
VOLUNTEER = "vol-1"

# 10 proposals; mallory blocks all 10 (100%), grace blocks 1 (10%).
N_SESSIONS = 10
MALLORY_BLOCKS = 10
GRACE_BLOCKS = 1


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


def _seed_voting_data(db_path: str) -> None:
    """Seed real governance vote sessions: mallory blocks >70% of proposals."""
    now = datetime.now(timezone.utc)
    conn = sqlite3.connect(db_path)
    try:
        # Same DDL the production main DB gets from migration 004
        conn.executescript(GOVERNANCE_MIGRATION.read_text())
        for i in range(N_SESSIONS):
            votes = {
                SABOTEUR: "no" if i < MALLORY_BLOCKS else "yes",
                BENIGN: "no" if i < GRACE_BLOCKS else "yes",
            }
            conn.execute(
                "INSERT INTO vote_sessions "
                "(id, proposal_id, cell_id, opened_at, closes_at, eligible_voters, votes) "
                "VALUES (?, ?, 'cell-1', ?, ?, ?, ?)",
                (
                    f"session-{i}",
                    f"proposal-{i}",
                    now.isoformat(),
                    (now + timedelta(hours=1)).isoformat(),
                    json.dumps([SABOTEUR, BENIGN]),
                    json.dumps(votes),
                ),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Main app DB (votes + care outreach) and VF DB (empty, real schema)."""
    main_db = tmp_path / "main_gap132.db"
    vf_db = tmp_path / "vf_gap132.db"

    _init_vf_db(str(vf_db))
    _seed_voting_data(str(main_db))

    # VFClient.get_votes() reads the main app DB through the same
    # convention the rest of the app uses (DB_PATH).
    monkeypatch.setenv("DB_PATH", str(main_db))

    conn = sqlite3.connect(str(main_db), check_same_thread=False)
    outreach_repo = CareOutreachRepository(conn)
    trust_service = WebOfTrustService(VouchRepository(conn))
    care_service = CareOutreachService(outreach_repo, trust_service)

    # A real human volunteer exists so outreach can be assigned
    care_service.register_volunteer(
        user_id=VOLUNTEER,
        name="Volunteer One",
        training=["active_listening", "conflict_de_escalation"],
        supervision_partner_id=VOLUNTEER,
        max_capacity=3,
    )

    agent = CounterPowerAgent(
        db_client=VFClient(db_path=str(vf_db)),
        care_outreach_service=care_service,
    )
    yield {"agent": agent, "care_service": care_service, "outreach_repo": outreach_repo}
    conn.close()


async def test_saboteur_detection_creates_active_outreach(env):
    """Detecting a >70% blocker routes them to care, not to a ban."""
    agent = env["agent"]
    care_service = env["care_service"]
    outreach_repo = env["outreach_repo"]

    proposals = await agent.analyze()

    assignment = outreach_repo.get_assignment_for_user(SABOTEUR)
    assert assignment is not None, (
        "saboteur detection must flag the user for care outreach"
    )
    assert assignment.status == OutreachStatus.ACTIVE
    assert assignment.outreach_volunteer_id == VOLUNTEER

    # The benign voter (10% blocks) is not flagged
    assert outreach_repo.get_assignment_for_user(BENIGN) is None

    # Detection still produces the community warning proposal
    titles = [p.title for p in proposals]
    assert any(SABOTEUR in t for t in titles)


async def test_saboteur_outreach_is_idempotent_on_rerun(env):
    """Re-running the agent must not create a duplicate assignment."""
    agent = env["agent"]
    outreach_repo = env["outreach_repo"]

    await agent.analyze()
    await agent.analyze()

    conn = outreach_repo.conn
    rows = conn.execute(
        "SELECT COUNT(*) FROM outreach_assignments WHERE flagged_user_id = ?",
        (SABOTEUR,),
    ).fetchone()
    assert rows[0] == 1
