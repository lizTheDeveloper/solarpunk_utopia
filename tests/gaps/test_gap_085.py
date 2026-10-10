"""
GAP-085 acceptance test: Perishables Dispatcher returns empty on DB failure
(swallowed exception).

Root cause (triage): _get_expiring_inventory caught every exception from
db_client.get_expiring_offers() and returned [] ("Failed to query VF
database, using empty list"), so analyze() returned [] normally, BaseAgent.run()
recorded the run as status='completed' with errors=None, and a DB outage was
indistinguishable from "nothing is expiring" — expiring food silently never
flagged. _find_matching_needs compounded it with a hardcoded
'Bob wants tomatoes' mock fallback on DB failure. The framework's own
convention is the opposite: BaseAgent.query_vf_data re-raises ("Don't mask
errors").

Acceptance (from triage):
- PerishablesDispatcher with a stub db_client whose get_expiring_offers()
  raises RuntimeError('db down').
- await agent.analyze() must let the failure be observable:
  pytest.raises(RuntimeError) succeeds (so BaseAgent.run's handler records
  the run as status='failed' with the error) instead of analyze() returning
  [] as if the inventory were empty.
- Also assert no run is recorded with status='completed', errors=None after
  a DB failure.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agents.framework import AgentConfig
from app.agents.perishables_dispatcher import PerishablesDispatcher
from app.clients.vf_client import VFClient
from app.database.db import DB_PATH

AGENT_NAME = "perishables-dispatcher"
VF_SCHEMA_SQL = (
    Path(__file__).resolve().parent.parent.parent
    / "valueflows_node" / "app" / "database" / "vf_schema.sql"
)


class _FailingDBClient:
    """Stand-in for a VF database that is down: every query raises."""

    async def get_expiring_offers(self, hours: int = 168):
        raise RuntimeError("db down")

    async def get_active_needs(self, category=None, location_id=None, limit=None):
        raise RuntimeError("db down")


async def test_analyze_raises_on_db_failure():
    """Core acceptance: a DB outage must not be swallowed into an empty
    'nothing is expiring' result."""
    agent = PerishablesDispatcher(
        config=AgentConfig(enabled=True),
        db_client=_FailingDBClient(),
    )

    with pytest.raises(RuntimeError, match="db down"):
        await agent.analyze()


async def test_find_matching_needs_does_not_fall_back_to_mock():
    """The hardcoded 'Bob wants tomatoes' fallback is fake data: on DB
    failure the needs query must fail observably, not invent a need."""
    agent = PerishablesDispatcher(
        config=AgentConfig(enabled=True),
        db_client=_FailingDBClient(),
    )
    item = {"resource": "tomatoes", "category": "food:produce"}

    with pytest.raises(RuntimeError, match="db down"):
        await agent._find_matching_needs(item)


async def test_failed_run_recorded_as_failed_not_completed():
    """BaseAgent.run() must record the run as status='failed' with the
    error — never as 'completed' with errors=None."""
    agent = PerishablesDispatcher(
        config=AgentConfig(enabled=True),
        db_client=_FailingDBClient(),
    )

    # run() itself must not crash the caller...
    marker = datetime.now(timezone.utc).isoformat()
    proposals = await agent.run()
    # ...and it produced no proposals.
    assert proposals == []

    conn = sqlite3.connect(str(DB_PATH))
    try:
        rows = conn.execute(
            "SELECT run_at, status, errors FROM agent_runs "
            "WHERE agent_name = ? AND run_at >= ? ORDER BY run_at",
            (AGENT_NAME, marker),
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 1, f"expected exactly one recorded run, got {rows}"
    _run_at, status, errors = rows[0]
    assert status == "failed", (
        f"a DB outage must be recorded as failed, got status={status!r}"
    )
    assert errors and "db down" in errors, (
        f"the recorded run must carry the error, got errors={errors!r}"
    )
    # And explicitly: no run was recorded as completed-with-no-errors.
    assert not any(r[1] == "completed" and r[2] is None for r in rows)


def _make_vf_db_with_expiring_offer(db_path: Path) -> str:
    """Build a real VF DB (node's own schema) with one active offer that
    expires in 6 hours — the node's convention for stored timestamps is
    naive ISO, as find_expiring_soon() builds its threshold."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(VF_SCHEMA_SQL.read_text())
        now = datetime.now()
        created = now.isoformat()
        conn.execute(
            "INSERT INTO agents (id, name, agent_type, created_at) "
            "VALUES ('a1', 'Alice', 'person', ?)",
            (created,),
        )
        conn.execute(
            "INSERT INTO locations (id, name, created_at) VALUES ('l1', 'Kitchen', ?)",
            (created,),
        )
        conn.execute(
            "INSERT INTO resource_specs (id, name, category, created_at) "
            "VALUES ('s1', 'Tomatoes', 'food', ?)",
            (created,),
        )
        conn.execute(
            "INSERT INTO listings ("
            "  id, listing_type, resource_spec_id, agent_id, location_id,"
            "  quantity, unit, available_from, available_until, title,"
            "  status, created_at"
            ") VALUES ('off1', 'offer', 's1', 'a1', 'l1', 5.0, 'lbs', ?, ?, "
            "'Tomatoes', 'active', ?)",
            (created, (now + timedelta(hours=6)).isoformat(), created),
        )
        conn.commit()
    finally:
        conn.close()
    return str(db_path)


async def test_expiring_food_is_actually_flagged_when_db_is_healthy(tmp_path):
    """The harm the swallowed exception caused: with a healthy DB holding an
    offer expiring in 6 hours, analyze() must produce a critical proposal.
    (Before the fix this path crashed on datetime subtraction inside
    get_expiring_offers / _hours_until_expiry, and the crash was swallowed
    into 'nothing is expiring'.)"""
    db_path = tmp_path / "valueflows_gap085.db"
    _make_vf_db_with_expiring_offer(db_path)

    agent = PerishablesDispatcher(
        config=AgentConfig(enabled=True),
        db_client=VFClient(db_path=str(db_path)),
    )

    proposals = await agent.analyze()

    assert len(proposals) == 1, (
        f"one offer expiring in 6h must yield one proposal, got "
        f"{[p.title for p in proposals]}"
    )
    proposal = proposals[0]
    assert proposal.data["item"]["resource"] == "Tomatoes"
    assert proposal.data["urgency"] == "critical"
    assert proposal.data["hours_until_expiry"] <= 12
