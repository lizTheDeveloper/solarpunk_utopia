"""
GAP-068: BaseAgent.query_vf_data Cannot Return VF Data.

app/clients/vf_client.py imported the ValueFlows node's own top-level
``app`` package (``from app.repositories.vf... import ...``) after a
``sys.path.insert`` of valueflows_node/.  But the root of this repository
has its *own* top-level ``app`` package — the one the agents live in — and
it is always already bound in sys.modules when an agent's lazy
``from app.clients.vf_client import VFClient`` runs.  The sys.path insert
cannot rebind an already-imported package, so the import resolved against
the root ``app`` package and raised:

    ModuleNotFoundError: No module named 'app.repositories.vf'

Acceptance (from triage):
- Seed a temp SQLite ValueFlows DB (schema + one active offer listing).
- Construct a BaseAgent subclass WITHOUT injecting db_client.
- ``offers = await agent.query_vf_data('offers')`` returns a list with
  >= 1 record and ``offers[0]['id']`` equals the seeded offer id.
- Secondary (triage evidence): 'matches' and 'exchanges' queries hit
  hasattr guards against VFClient methods that do not exist and silently
  return []; after the fix they return the real seeded rows.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agents.framework.base_agent import BaseAgent

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
VF_DATABASE_DIR = REPO_ROOT / "valueflows_node" / "app" / "database"
VF_SCHEMA_SQL = VF_DATABASE_DIR / "vf_schema.sql"
VF_MIGRATIONS_DIR = VF_DATABASE_DIR / "migrations"


def _init_vf_db(db_path: str) -> None:
    """Create the ValueFlows schema in a fresh temp database.

    Applies the node's own schema.sql plus every migration, mirroring
    valueflows_node/app/database/db.py::initialize_schema.
    """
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


OFFER_ID = "listing-offer-1"
NEED_ID = "listing-need-1"
MATCH_ID = "match-1"
EXCHANGE_ID = "exchange-1"
AGENT_ID = "agent-provider-1"
RECEIVER_ID = "agent-receiver-1"
LOCATION_ID = "location-1"
SPEC_ID = "spec-tomatoes-1"


def _seed_vf_data(db_path: str) -> None:
    """Seed one agent, one location, one spec, one active offer, one
    active need, one match, one exchange."""
    now = datetime.now(timezone.utc)
    created = now.isoformat()
    later = (now + timedelta(days=3)).isoformat()

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO agents (id, name, agent_type, created_at) "
            "VALUES (?, ?, 'person', ?)",
            (AGENT_ID, "Provider One", created),
        )
        conn.execute(
            "INSERT INTO agents (id, name, agent_type, created_at) "
            "VALUES (?, ?, 'person', ?)",
            (RECEIVER_ID, "Receiver Two", created),
        )
        conn.execute(
            "INSERT INTO locations (id, name, created_at) VALUES (?, ?, ?)",
            (LOCATION_ID, "Commune Greenhouse", created),
        )
        conn.execute(
            "INSERT INTO resource_specs (id, name, category, created_at) "
            "VALUES (?, ?, 'food', ?)",
            (SPEC_ID, "Heirloom Tomatoes", created),
        )
        conn.execute(
            "INSERT INTO listings ("
            "  id, listing_type, resource_spec_id, agent_id, location_id,"
            "  quantity, unit, available_from, available_until, title,"
            "  description, status, created_at"
            ") VALUES (?, 'offer', ?, ?, ?, 5.0, 'lbs', ?, ?, ?, ?, 'active', ?)",
            (
                OFFER_ID,
                SPEC_ID,
                AGENT_ID,
                LOCATION_ID,
                created,
                later,
                "Heirloom tomatoes from the greenhouse",
                "Ripe and ready for pickup",
                created,
            ),
        )
        conn.execute(
            "INSERT INTO listings ("
            "  id, listing_type, resource_spec_id, agent_id, location_id,"
            "  quantity, unit, available_from, available_until, title,"
            "  description, status, created_at"
            ") VALUES (?, 'need', ?, ?, ?, 2.0, 'lbs', ?, ?, ?, ?, 'active', ?)",
            (
                NEED_ID,
                SPEC_ID,
                RECEIVER_ID,
                LOCATION_ID,
                created,
                later,
                "Tomatoes for Saturday soup",
                "Needed for the work party stew",
                created,
            ),
        )
        conn.execute(
            "INSERT INTO matches ("
            "  id, offer_id, need_id, provider_id, receiver_id, status,"
            "  match_score, proposed_quantity, proposed_unit, created_at"
            ") VALUES (?, ?, ?, ?, ?, 'suggested', 0.9, 2.0, 'lbs', ?)",
            (MATCH_ID, OFFER_ID, NEED_ID, AGENT_ID, RECEIVER_ID, created),
        )
        conn.execute(
            "INSERT INTO exchanges ("
            "  id, match_id, provider_id, receiver_id, resource_spec_id,"
            "  quantity, unit, location_id, status, created_at"
            ") VALUES (?, ?, ?, ?, ?, 2.0, 'lbs', ?, 'planned', ?)",
            (EXCHANGE_ID, MATCH_ID, AGENT_ID, RECEIVER_ID, SPEC_ID, LOCATION_ID, created),
        )
        conn.commit()
    finally:
        conn.close()


class _StubAgent(BaseAgent):
    """Minimal concrete BaseAgent; analyze is irrelevant for this test."""

    async def analyze(self):
        return []


@pytest.fixture
def vf_db(tmp_path, monkeypatch):
    db_path = tmp_path / "valueflows_gap068.db"
    _init_vf_db(str(db_path))
    _seed_vf_data(str(db_path))
    # VFClient() (no explicit db_path) must be able to find the temp DB
    # through the same env var the rest of the app uses for the VF DB.
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    return str(db_path)


@pytest.mark.asyncio
async def test_query_vf_data_offers_returns_seeded_offer(vf_db):
    """Core acceptance: agent with NO injected db_client gets real VF data."""
    agent = _StubAgent("gap068-stub")
    assert agent.db_client is None  # not injected

    offers = await agent.query_vf_data("offers")

    assert isinstance(offers, list)
    assert len(offers) >= 1
    assert offers[0]["id"] == OFFER_ID
    # Auto-initialization really produced a usable client
    assert agent.db_client is not None
    assert type(agent.db_client).__name__ == "VFClient"
    # Denormalized fields come from the seeded rows, not placeholders
    assert offers[0]["user_name"] == "Provider One"
    assert offers[0]["resource"] == "Heirloom Tomatoes"
    assert offers[0]["location"] == "Commune Greenhouse"


@pytest.mark.asyncio
async def test_query_vf_data_needs_returns_seeded_need(vf_db):
    agent = _StubAgent("gap068-stub")
    needs = await agent.query_vf_data("needs")
    assert isinstance(needs, list)
    assert any(n["id"] == NEED_ID for n in needs)


@pytest.mark.asyncio
async def test_query_vf_data_matches_and_exchanges_are_real(vf_db):
    """Secondary triage evidence: matches/exchanges used to silently
    return [] because VFClient lacked those methods."""
    agent = _StubAgent("gap068-stub")

    matches = await agent.query_vf_data("matches")
    assert isinstance(matches, list)
    assert any(m["id"] == MATCH_ID for m in matches)

    exchanges = await agent.query_vf_data("exchanges")
    assert isinstance(exchanges, list)
    assert any(e["id"] == EXCHANGE_ID for e in exchanges)


@pytest.mark.asyncio
async def test_query_vf_data_unknown_query_raises(vf_db):
    agent = _StubAgent("gap068-stub")
    with pytest.raises(ValueError):
        await agent.query_vf_data("not-a-real-query")
