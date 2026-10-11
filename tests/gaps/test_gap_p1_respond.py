"""P1 acceptance: the one-tap response and two-sided consent.

A newcomer sees an offer and taps "I'd like this" (or taps "I can help"
on a need). That single tap:
  - creates a match between the two people, with the caller's consent
    already recorded;
  - does NOT complete the exchange - the other person must still say yes.

When the other person accepts, the match becomes accepted and a real
exchange is created from the listing's own data (its resource, quantity,
unit and the two people) - nothing is fabricated.

Also covered: one tap is idempotent, and anonymous listings / own
listings cannot be responded to (there is no one to reply to).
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


def _make_listing(vf_env, listing_type, agent_id, spec_id,
                  quantity=2, unit="lbs", title=None, anonymous=False):
    listing = Listing(
        id=f"listing:{uuid.uuid4()}",
        listing_type=listing_type,
        resource_spec_id=spec_id,
        agent_id=None if anonymous else agent_id,
        anonymous=anonymous,
        quantity=quantity,
        unit=unit,
        title=title,
        created_at=datetime.now(),
    )
    conn = sqlite3.connect(vf_env["vf_db_path"])
    conn.row_factory = sqlite3.Row
    try:
        return ListingRepository(conn).create(listing)
    finally:
        conn.close()


def _people(vf_env):
    """Two registered people with agent rows (FK target for listings)."""
    alice, token_alice = register_user("Alice")
    bob, token_bob = register_user("Bob")
    seed_agent(vf_env, alice.id, "Alice")
    seed_agent(vf_env, bob.id, "Bob")
    return alice, bob, token_alice, token_bob


def test_respond_to_offer_creates_match_with_callers_consent(client, vf_env):
    alice, bob, token_alice, token_bob = _people(vf_env)
    seed_resource_spec(vf_env, "spec:tomatoes")
    offer = _make_listing(vf_env, ListingType.OFFER, alice.id, "spec:tomatoes",
                          quantity=3, unit="lbs", title="Fresh tomatoes")

    resp = client.post(
        f"/vf/listings/{offer.id}/respond",
        headers={"Authorization": f"Bearer {token_bob}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["status"] == "created"
    match = body["match"]
    # Bob tapped "I'd like this": Alice provides, Bob receives
    assert match["provider_id"] == alice.id
    assert match["receiver_id"] == bob.id
    # One-tap records Bob's consent only - Alice must still say yes
    assert match["receiver_approved"] is True
    assert match["provider_approved"] is False
    assert match["status"] == "suggested"
    assert match["offer_id"] == offer.id
    assert match["need_id"] is None
    # The other person is identified by name, for the message thread
    assert body["other_user"] == {"id": alice.id, "name": "Alice"}

    # One tap is idempotent: tapping again returns the same match
    resp = client.post(
        f"/vf/listings/{offer.id}/respond",
        headers={"Authorization": f"Bearer {token_bob}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "existing"
    assert resp.json()["match"]["id"] == match["id"]


def test_respond_to_need_makes_caller_the_provider(client, vf_env):
    alice, bob, token_alice, token_bob = _people(vf_env)
    seed_resource_spec(vf_env, "spec:bees")
    need = _make_listing(vf_env, ListingType.NEED, alice.id, "spec:bees",
                         quantity=2, unit="hours", title="Beekeeping help")

    # Bob taps "I can help": Bob provides, Alice receives
    resp = client.post(
        f"/vf/listings/{need.id}/respond",
        headers={"Authorization": f"Bearer {token_bob}"},
    )
    assert resp.status_code == 200, resp.text
    match = resp.json()["match"]
    assert match["provider_id"] == bob.id
    assert match["receiver_id"] == alice.id
    assert match["provider_approved"] is True
    assert match["receiver_approved"] is False
    assert match["need_id"] == need.id
    assert match["offer_id"] is None


def test_two_sided_consent_creates_real_exchange(client, vf_env):
    alice, bob, token_alice, token_bob = _people(vf_env)
    seed_resource_spec(vf_env, "spec:tomatoes")
    offer = _make_listing(vf_env, ListingType.OFFER, alice.id, "spec:tomatoes",
                          quantity=3, unit="lbs", title="Fresh tomatoes")

    match_id = client.post(
        f"/vf/listings/{offer.id}/respond",
        headers={"Authorization": f"Bearer {token_bob}"},
    ).json()["match"]["id"]

    # No exchange exists before Alice says yes
    resp = client.get("/vf/exchanges/")
    assert resp.status_code == 200
    assert all(e["match_id"] != match_id for e in resp.json()["exchanges"])

    resp = client.post(
        f"/vf/matches/{match_id}/accept",
        headers={"Authorization": f"Bearer {token_alice}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "accepted"
    assert body["fully_approved"] is True

    exchange = body["exchange"]
    assert exchange is not None, "two-sided consent must arrange the exchange"
    # The exchange carries the listing's real data - no placeholders
    assert exchange["provider_id"] == alice.id
    assert exchange["receiver_id"] == bob.id
    assert exchange["resource_spec_id"] == "spec:tomatoes"
    assert exchange["quantity"] == 3
    assert exchange["unit"] == "lbs"
    assert exchange["match_id"] == match_id

    # It appears in the exchanges list, with both people's names
    resp = client.get("/vf/exchanges/")
    exchanges = resp.json()["exchanges"]
    mine = [e for e in exchanges if e["id"] == exchange["id"]]
    assert len(mine) == 1
    assert mine[0]["provider"] == {"id": alice.id, "name": "Alice"}
    assert mine[0]["receiver"] == {"id": bob.id, "name": "Bob"}
    assert mine[0]["resource_specification"]["name"] == "tomatoes"


def test_respond_rejects_own_listing(client, vf_env):
    alice, bob, token_alice, token_bob = _people(vf_env)
    seed_resource_spec(vf_env, "spec:tomatoes")
    offer = _make_listing(vf_env, ListingType.OFFER, alice.id, "spec:tomatoes")

    resp = client.post(
        f"/vf/listings/{offer.id}/respond",
        headers={"Authorization": f"Bearer {token_alice}"},
    )
    assert resp.status_code == 400


def test_respond_rejects_anonymous_listing(client, vf_env):
    alice, bob, token_alice, token_bob = _people(vf_env)
    seed_resource_spec(vf_env, "spec:tomatoes")
    gift = _make_listing(vf_env, ListingType.OFFER, None, "spec:tomatoes",
                         anonymous=True)

    # Anonymous gifts have no one to reply to - say so honestly
    resp = client.post(
        f"/vf/listings/{gift.id}/respond",
        headers={"Authorization": f"Bearer {token_bob}"},
    )
    assert resp.status_code == 400
    assert "anonymous" in resp.json()["detail"].lower()


def test_respond_requires_authentication(client, vf_env):
    alice, bob, token_alice, token_bob = _people(vf_env)
    seed_resource_spec(vf_env, "spec:tomatoes")
    offer = _make_listing(vf_env, ListingType.OFFER, alice.id, "spec:tomatoes")

    resp = client.post(f"/vf/listings/{offer.id}/respond")
    assert resp.status_code == 401
