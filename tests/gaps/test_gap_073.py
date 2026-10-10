"""
GAP-073 acceptance test: Inventory agent usage rate is a hardcoded heuristic;
VF consume events are never queried.

Root cause (triage): InventoryAgent._calculate_usage_rate ignored db_client
entirely and returned per-category constants (0.1 for 'seeds:', 5.0 for
'soil:', 0.0 for 'tools:', 1.0 otherwise), and VFClient had no method to
query consume events at all — even though the events table holds real
action='consume' rows with quantity/occurred_at.

Acceptance (from triage):
- Build a temporary valueflows.db and seed consume events for a resource
  (12 units of a 'seeds:'-category resource consumed over 6 days, plus its
  resource spec).
- Create InventoryAgent(db_client=VFClient(db_path=tmp_db)) and call
  `await agent._calculate_usage_rate(item)` for an inventory item matching
  that resource.
- Assert the returned rate is computed from the consume events
  (~2.0 units/day) and is NOT the category constant (0.1).

Fails today: the method ignores db_client and returns 0.1 for 'seeds:';
VFClient has no method to query consume events.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agents.inventory_agent import InventoryAgent
from app.clients.vf_client import VFClient

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
VF_SCHEMA_SQL = REPO_ROOT / "valueflows_node" / "app" / "database" / "vf_schema.sql"

SPEC_ID = "spec-tomato-seeds"
SPEC_NAME = "Tomato Seeds"
AGENT_ID = "agent-pantry"
LOCATION_ID = "location-pantry"
OFFER_ID = "listing-offer-seeds"
NO_EVENTS_SPEC_ID = "spec-basil-seeds"
NO_EVENTS_OFFER_ID = "listing-offer-basil"

# 12 units consumed over a 6-day span -> 2.0 units/day.
# Events of 3 units at days -6, -4, -2, 0.
CONSUME_EVENT_DAYS = [6, 4, 2, 0]
CONSUME_EVENT_QUANTITY = 3.0
EXPECTED_RATE = 12.0 / 6.0  # 2.0 units/day


def _init_vf_db(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(VF_SCHEMA_SQL.read_text())
        conn.commit()
    finally:
        conn.close()


def _seed_vf_db(db_path: str) -> None:
    now = datetime.now(timezone.utc)
    created = now.isoformat()
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO agents (id, name, agent_type, created_at) "
            "VALUES (?, ?, 'person', ?)",
            (AGENT_ID, "Pantry Keeper", created),
        )
        conn.execute(
            "INSERT INTO locations (id, name, created_at) VALUES (?, ?, ?)",
            (LOCATION_ID, "Community Pantry", created),
        )
        conn.execute(
            "INSERT INTO resource_specs (id, name, category, created_at) "
            "VALUES (?, ?, 'seeds', ?)",
            (SPEC_ID, SPEC_NAME, created),
        )
        conn.execute(
            "INSERT INTO resource_specs (id, name, category, created_at) "
            "VALUES (?, ?, 'seeds', ?)",
            (NO_EVENTS_SPEC_ID, "Basil Seeds", created),
        )
        # Active offers so get_inventory_by_location() returns real items.
        for offer_id, spec_id in (
            (OFFER_ID, SPEC_ID),
            (NO_EVENTS_OFFER_ID, NO_EVENTS_SPEC_ID),
        ):
            conn.execute(
                "INSERT INTO listings ("
                "  id, listing_type, resource_spec_id, agent_id, location_id,"
                "  quantity, unit, available_from, available_until, title,"
                "  status, created_at"
                ") VALUES (?, 'offer', ?, ?, ?, 50.0, 'packets', ?, ?, ?, 'active', ?)",
                (
                    offer_id,
                    spec_id,
                    AGENT_ID,
                    LOCATION_ID,
                    created,
                    (now + timedelta(days=30)).isoformat(),
                    f"Offer: {spec_id}",
                    created,
                ),
            )
        # 12 units of the tomato-seed spec consumed over 6 days.
        for i, days_ago in enumerate(CONSUME_EVENT_DAYS):
            occurred = (now - timedelta(days=days_ago)).isoformat()
            conn.execute(
                "INSERT INTO events ("
                "  id, action, resource_spec_id, quantity, unit, agent_id,"
                "  occurred_at, created_at"
                ") VALUES (?, 'consume', ?, ?, 'packets', ?, ?, ?)",
                (f"event-consume-{i}", SPEC_ID, CONSUME_EVENT_QUANTITY,
                 AGENT_ID, occurred, occurred),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def inventory_agent(tmp_path):
    db_path = tmp_path / "valueflows_gap073.db"
    _init_vf_db(str(db_path))
    _seed_vf_db(str(db_path))
    agent = InventoryAgent(db_client=VFClient(db_path=str(db_path)))
    return agent


async def test_usage_rate_computed_from_consume_events(inventory_agent):
    """Core acceptance: rate for a 'seeds:' item with 12 consume units over
    6 days is ~2.0 units/day — computed from events, not the 0.1 constant."""
    agent = inventory_agent
    item = {
        "id": OFFER_ID,
        "resource": SPEC_NAME,
        "category": "seeds:vegetables",
        "resource_spec_id": SPEC_ID,
        "quantity": 50,
        "unit": "packets",
    }

    rate = await agent._calculate_usage_rate(item)

    assert rate == pytest.approx(EXPECTED_RATE, abs=0.1), (
        f"expected ~{EXPECTED_RATE} units/day from the 12 consume events "
        f"over 6 days, got {rate}"
    )
    # Must not be the hardcoded 'seeds:' category constant.
    assert rate != 0.1


async def test_usage_rate_via_real_inventory_listing(inventory_agent):
    """Drive the item through the public interface: the inventory item is
    exactly what VFClient.get_inventory_by_location() returns (with its
    listing_obj), and the rate still comes from the seeded consume events."""
    agent = inventory_agent

    inventory = await agent.db_client.get_inventory_by_location()
    items = [it for it in inventory if it["resource"] == SPEC_NAME]
    assert items, "seeded offer should appear in get_inventory_by_location()"
    item = items[0]

    rate = await agent._calculate_usage_rate(item)

    assert rate == pytest.approx(EXPECTED_RATE, abs=0.1), (
        f"expected ~{EXPECTED_RATE} units/day from consume events, got {rate}"
    )
    assert rate != 0.1


async def test_usage_rate_zero_when_no_consume_events(inventory_agent):
    """A resource with an offer but NO consume events must not be assigned a
    fabricated category constant — the honest rate is 0.0 (no observed use)."""
    agent = inventory_agent
    item = {
        "id": NO_EVENTS_OFFER_ID,
        "resource": "Basil Seeds",
        "category": "seeds:vegetables",
        "resource_spec_id": NO_EVENTS_SPEC_ID,
        "quantity": 50,
        "unit": "packets",
    }

    rate = await agent._calculate_usage_rate(item)

    assert rate == 0.0
