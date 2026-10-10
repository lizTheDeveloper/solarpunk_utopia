"""
GAP-173 acceptance test: Agent Scheduling Not Implemented.

Root cause (triage): GET /agents built each agent dict from settings/stats
and hardcoded `"next_scheduled_run": None,  # TODO: implement scheduling`,
so every response returned next_scheduled_run=null even though every agent
run is recorded (agent_runs) and each agent has a run interval
(check_interval_seconds). The AgentScheduler service existed but was never
wired into the app, and the endpoint derived nothing from scheduler state.

Acceptance (from triage):
- Seed an agent stats row with last_run=T (via AgentStatsRepository).
- Ensure the agent is enabled.
- GET /agents and assert for that agent that next_scheduled_run is a
  non-null ISO-8601 string equal to (approximately, within interval)
  T + run_interval_seconds.
- Fails today because the field is always None; passes once the endpoint
  computes the next run from last_run + check_interval_seconds.
"""

import asyncio
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.database.agent_stats_repository import AgentStatsRepository
from app.main import app

AGENT_NAME = "permaculture-planner"


def test_next_scheduled_run_computed_from_last_run_and_interval():
    # Seed a run so the agent has a real last_run timestamp.
    t_before = datetime.now(timezone.utc)
    asyncio.run(AgentStatsRepository().record_run(
        agent_name=AGENT_NAME,
        proposals_created=0,
    ))

    client = TestClient(app)
    token = client.post(
        "/auth/register", json={"name": "gap173-viewer"}
    ).json()["token"]

    response = client.get("/agents", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"

    agents = {a["id"]: a for a in response.json()["agents"]}
    agent = agents[AGENT_NAME]

    # The agent is enabled and has a recorded run.
    assert agent["enabled"] is True
    assert agent["last_run"] is not None, (
        f"seeded run should be visible in last_run, got {agent['last_run']!r}"
    )

    # Core acceptance: next_scheduled_run is a real, non-null ISO-8601
    # timestamp equal to last_run + run_interval_seconds (approx).
    assert agent["next_scheduled_run"] is not None, (
        "next_scheduled_run must be computed from last_run + "
        "run_interval_seconds, got null"
    )

    last_run = datetime.fromisoformat(agent["last_run"])
    interval = agent["run_interval_seconds"]
    expected = last_run + timedelta(seconds=interval)
    next_run = datetime.fromisoformat(agent["next_scheduled_run"])

    assert abs((next_run - expected).total_seconds()) < 5, (
        f"next_scheduled_run {next_run.isoformat()} should be "
        f"last_run ({last_run.isoformat()}) + interval ({interval}s)"
    )
    # And it is consistent with when the run actually happened.
    assert (next_run - t_before).total_seconds() >= interval - 5
