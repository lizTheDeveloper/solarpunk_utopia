"""
GAP-075: Work Party Scheduler Availability Not Queried.

app/agents/work_party_scheduler.py:165 called
``self.vf.get_commitments(status="accepted", plan_id=...)``, but BaseAgent
never assigns ``self.vf`` (it only defines agent_name/config/db_client/
bundle_publisher/llm_client).  Every availability query raised
``AttributeError``, which BaseAgent.run() swallowed, so the agent
returned zero proposals for every plan.  The weather half was a
hardcoded "good planting conditions (mild temps, no rain)" string for
any location containing garden/plot/outdoor.

Acceptance (from triage):
- Seed a temp VF sqlite DB with 3 commitments of status='accepted',
  plan_id='plan:test', agents a1/a2/a3 with distinct due_dates.
- Construct WorkPartyScheduler(db_client=VFClient(tmp_db));
  ``await scheduler._get_available_participants({'id': 'plan:test'})``
  must return 3 participants whose user_ids are {a1, a2, a3} with
  availability datetimes matching the due_dates.
- With a mocked weather provider injected,
  ``await scheduler._get_weather_note({'location': 'Community Garden'}, ts)``
  must return the provider's forecast (e.g. 'rain expected') rather than
  the hardcoded 'good planting conditions' string.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pytest

from app.agents.work_party_scheduler import WorkPartyScheduler
from app.clients.vf_client import VFClient

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
VF_DATABASE_DIR = REPO_ROOT / "valueflows_node" / "app" / "database"
VF_SCHEMA_SQL = VF_DATABASE_DIR / "vf_schema.sql"
VF_MIGRATIONS_DIR = VF_DATABASE_DIR / "migrations"

PLAN_ID = "plan:test"
AGENTS = ("a1", "a2", "a3")
DUE_DATES = {
    "a1": "2026-10-12T09:00:00",
    "a2": "2026-10-13T09:00:00",
    "a3": "2026-10-14T09:00:00",
}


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
    """VF DB with 3 accepted commitments on one plan by 3 agents."""
    db_path = tmp_path / "valueflows_gap075.db"
    _init_vf_db(str(db_path))

    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(db_path)
    try:
        for agent_id in AGENTS:
            conn.execute(
                "INSERT INTO agents (id, name, agent_type, created_at) "
                "VALUES (?, ?, 'person', ?)",
                (agent_id, f"Agent {agent_id}", now),
            )
        conn.execute(
            "INSERT INTO plans (id, name, status, created_at) "
            "VALUES (?, 'Test Work Party Plan', 'active', ?)",
            (PLAN_ID, now),
        )
        for agent_id in AGENTS:
            conn.execute(
                "INSERT INTO commitments "
                "(id, agent_id, action, status, plan_id, due_date, created_at) "
                "VALUES (?, ?, 'work-party-help', 'accepted', ?, ?, ?)",
                (f"commit-{agent_id}", agent_id, PLAN_ID,
                 DUE_DATES[agent_id], now),
            )
        conn.commit()
    finally:
        conn.close()
    return str(db_path)


@pytest.mark.asyncio
async def test_get_available_participants_queries_real_commitments(vf_db):
    """Availability must come from the real commitments table, not a
    crash (AttributeError: no attribute 'vf') or mock data."""
    scheduler = WorkPartyScheduler(db_client=VFClient(vf_db))

    participants = await scheduler._get_available_participants({"id": PLAN_ID})

    assert len(participants) == 3
    user_ids = {p["user_id"] for p in participants}
    assert user_ids == set(AGENTS)
    for p in participants:
        expected = [datetime.fromisoformat(DUE_DATES[p["user_id"]])]
        assert p["availability"] == expected


class _FakeWeatherProvider:
    """In-test fake of the weather provider interface."""

    def __init__(self, forecast: Optional[str]):
        self.forecast = forecast
        self.calls = []

    async def get_forecast(self, location: str, when: datetime) -> Optional[str]:
        self.calls.append((location, when))
        return self.forecast


@pytest.mark.asyncio
async def test_get_weather_note_uses_injected_provider(vf_db):
    """The weather note must be the provider's real forecast, not the
    hardcoded 'good planting conditions' string."""
    provider = _FakeWeatherProvider("rain expected")
    scheduler = WorkPartyScheduler(db_client=VFClient(vf_db), weather_provider=provider)

    ts = datetime(2026, 10, 12, 9, 0)
    note = await scheduler._get_weather_note({"location": "Community Garden"}, ts)

    assert note == "rain expected"
    assert "good planting conditions" not in note.lower()
    assert len(provider.calls) == 1
    assert provider.calls[0] == ("Community Garden", ts)


@pytest.mark.asyncio
async def test_get_weather_note_without_provider_is_honest(vf_db):
    """With no weather source configured, the scheduler must not fabricate
    a favorable forecast."""
    scheduler = WorkPartyScheduler(db_client=VFClient(vf_db))

    note = await scheduler._get_weather_note(
        {"location": "Community Garden"}, datetime(2026, 10, 12, 9, 0)
    )

    assert note == ""
    assert "good planting conditions" not in note.lower()
