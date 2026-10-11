"""P1 acceptance: completing an exchange records a real transfer event.

When a party confirms an exchange, the node records a real transfer event
from the exchange's own data - its resource, quantity, unit and the two
people. The old client-side placeholder (resource_specification_id
'placeholder', quantity 0) is gone: the server records what actually
moved, and only the parties to the exchange may confirm it.
"""
import sqlite3
import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from tests.gaps.support import register_user, seed_agent, seed_resource_spec, vf_env  # noqa: F401  (fixture)

from valueflows_node.app.main import app
from valueflows_node.app.models.vf.listing import Listing, ListingType
from valueflows_node.app.repositories.vf.listing_repo import ListingRepository


@pytest.fixture
def client(vf_env):
    with TestClient(app) as c:
        yield c


def _arrange_exchange(vf_env, client):
    """Two people, an offer, one tap + one accept -> a real exchange."""
    alice, token_alice = register_user("Alice")
    bob, token_bob = register_user("Bob")
    seed_agent(vf_env, alice.id, "Alice")
    seed_agent(vf_env, bob.id, "Bob")
    seed_resource_spec(vf_env, "spec:tomatoes")

    listing = Listing(
        id=f"listing:{uuid.uuid4()}",
        listing_type=ListingType.OFFER,
        resource_spec_id="spec:tomatoes",
        agent_id=alice.id,
        quantity=3,
        unit="lbs",
        title="Fresh tomatoes",
        created_at=datetime.now(),
    )
    conn = sqlite3.connect(vf_env["vf_db_path"])
    conn.row_factory = sqlite3.Row
    try:
        ListingRepository(conn).create(listing)
    finally:
        conn.close()

    match_id = client.post(
        f"/vf/listings/{listing.id}/respond",
        headers={"Authorization": f"Bearer {token_bob}"},
    ).json()["match"]["id"]

    body = client.post(
        f"/vf/matches/{match_id}/accept",
        headers={"Authorization": f"Bearer {token_alice}"},
    ).json()
    return alice, bob, token_alice, token_bob, body["exchange"]["id"]


def _rows(vf_env, query, params=()):
    conn = sqlite3.connect(vf_env["vf_db_path"])
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()


def test_completion_records_real_transfer_event(client, vf_env):
    alice, bob, token_alice, token_bob, exchange_id = _arrange_exchange(vf_env, client)

    # Alice (provider) confirms
    resp = client.patch(
        f"/vf/exchanges/{exchange_id}/complete",
        headers={"Authorization": f"Bearer {token_alice}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["fully_completed"] is False

    event = body["event"]
    # The event carries the exchange's real data - no placeholder
    assert event["action"] == "transfer"
    assert event["resource_spec_id"] == "spec:tomatoes"
    assert event["quantity"] == 3
    assert event["unit"] == "lbs"
    assert event["from_agent_id"] == alice.id
    assert event["to_agent_id"] == bob.id
    assert event["exchange_id"] == exchange_id

    row = _rows(vf_env, "SELECT * FROM events WHERE id = ?", (event["id"],))[0]
    assert row["resource_spec_id"] == "spec:tomatoes"
    assert row["quantity"] == 3

    # Bob (receiver) confirms -> exchange complete
    resp = client.patch(
        f"/vf/exchanges/{exchange_id}/complete",
        headers={"Authorization": f"Bearer {token_bob}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["fully_completed"] is True
    assert body["exchange"]["status"] == "completed"
    assert body["exchange"]["provider"] == {"id": alice.id, "name": "Alice"}
    assert body["exchange"]["receiver"] == {"id": bob.id, "name": "Bob"}

    # Two real events, one per party - nothing placeholder
    events = _rows(vf_env, "SELECT * FROM events WHERE exchange_id = ?", (exchange_id,))
    assert len(events) == 2
    assert all(e["resource_spec_id"] == "spec:tomatoes" for e in events)
    assert all(e["quantity"] == 3 for e in events)


def test_completion_rejects_double_confirm_stranger_and_anonymous(client, vf_env):
    alice, bob, token_alice, token_bob, exchange_id = _arrange_exchange(vf_env, client)

    client.patch(
        f"/vf/exchanges/{exchange_id}/complete",
        headers={"Authorization": f"Bearer {token_alice}"},
    )

    # Same party twice -> refused
    resp = client.patch(
        f"/vf/exchanges/{exchange_id}/complete",
        headers={"Authorization": f"Bearer {token_alice}"},
    )
    assert resp.status_code == 400

    # A stranger -> refused
    carol, token_carol = register_user("Carol")
    seed_agent(vf_env, carol.id, "Carol")
    resp = client.patch(
        f"/vf/exchanges/{exchange_id}/complete",
        headers={"Authorization": f"Bearer {token_carol}"},
    )
    assert resp.status_code == 403

    # No token -> refused
    resp = client.patch(f"/vf/exchanges/{exchange_id}/complete")
    assert resp.status_code == 401
