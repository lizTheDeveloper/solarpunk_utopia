"""GAP-089 acceptance: GET /vf/exchanges/?agent_id must return the agent's exchanges.

The triage found ExchangeRepository has no find_by_agent, so the guard at
exchanges.py:25 (`... if hasattr(exchange_repo, 'find_by_agent') else []`)
always took the else branch and the endpoint unconditionally returned
{"exchanges": [], "count": 0} regardless of stored data.

Acceptance: create three exchanges - one with provider_id=agent:A, one with
receiver_id=agent:A, one involving only agent:B - in a temp sqlite DB, then
GET /vf/exchanges/?agent_id=agent:A must contain exactly the two agent:A
exchanges and not agent:B's.
"""
import sqlite3
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from tests.gaps.support import seed_agent, seed_resource_spec, vf_env  # noqa: F401  (fixture)

from valueflows_node.app.main import app


@pytest.fixture
def client(vf_env):
    with TestClient(app) as c:
        yield c


def _make_exchange(vf_env, exchange_id, provider_id, receiver_id, created_at):
    """Create an exchange through the public repository on its own connection."""
    from valueflows_node.app.models.vf.exchange import Exchange
    from valueflows_node.app.repositories.vf.exchange_repo import ExchangeRepository

    exchange = Exchange(
        id=exchange_id,
        provider_id=provider_id,
        receiver_id=receiver_id,
        resource_spec_id="spec:tomatoes",
        quantity=2,
        unit="lbs",
        created_at=created_at,
    )
    conn = sqlite3.connect(vf_env["vf_db_path"])
    conn.row_factory = sqlite3.Row
    try:
        repo = ExchangeRepository(conn)
        return repo.create(exchange)
    finally:
        conn.close()


def test_get_exchanges_by_agent_returns_only_that_agents_exchanges(client, vf_env):
    seed_agent(vf_env, "agent:A", "Agent A")
    seed_agent(vf_env, "agent:B", "Agent B")
    seed_resource_spec(vf_env, "spec:tomatoes", "food")

    # A is provider, A is receiver, and one involving only B
    _make_exchange(vf_env, "exchange:a-provides", "agent:A", "agent:B",
                   datetime(2026, 10, 1, 12, 0, 0))
    _make_exchange(vf_env, "exchange:a-receives", "agent:B", "agent:A",
                   datetime(2026, 10, 2, 12, 0, 0))
    _make_exchange(vf_env, "exchange:b-only", "agent:B", "agent:B",
                   datetime(2026, 10, 3, 12, 0, 0))

    resp = client.get("/vf/exchanges/", params={"agent_id": "agent:A"})
    assert resp.status_code == 200, resp.text
    body = resp.json()

    ids = {e["id"] for e in body["exchanges"]}
    assert ids == {"exchange:a-provides", "exchange:a-receives"}, (
        f"Expected exactly agent:A's exchanges, got: {ids}"
    )
    assert body["count"] == 2
    assert "exchange:b-only" not in ids

    # Unfiltered listing still returns everything (no regression)
    resp = client.get("/vf/exchanges/")
    assert resp.status_code == 200
    assert resp.json()["count"] == 3


def test_exchange_repository_has_working_find_by_agent(vf_env):
    """Direct repo call (the triage noted it raises AttributeError today)."""
    from valueflows_node.app.repositories.vf.exchange_repo import ExchangeRepository

    seed_agent(vf_env, "agent:A", "Agent A")
    seed_agent(vf_env, "agent:B", "Agent B")
    seed_resource_spec(vf_env, "spec:tomatoes", "food")

    _make_exchange(vf_env, "exchange:a-provides", "agent:A", "agent:B",
                   datetime(2026, 10, 1, 12, 0, 0))
    _make_exchange(vf_env, "exchange:b-only", "agent:B", "agent:B",
                   datetime(2026, 10, 3, 12, 0, 0))

    conn = sqlite3.connect(vf_env["vf_db_path"])
    conn.row_factory = sqlite3.Row
    try:
        repo = ExchangeRepository(conn)
        found = repo.find_by_agent("agent:A")
    finally:
        conn.close()
    assert [e.id for e in found] == ["exchange:a-provides"]
