"""GAP-182 acceptance: POST /vf/listings must require auth and take the
posting agent from the session, never from the request body.

Triage acceptance:
- POST /vf/listings: 401 without token
- user A posting agent_id=B -> 403 or stored as A

Plus the privacy rule for this app: an anonymous gift must mean
agent_id=None in the database no matter what the body claims.
"""
import pytest
from fastapi.testclient import TestClient

from tests.gaps.support import (
    fetch_rows,
    register_user,
    seed_agent,
    seed_resource_spec,
    vf_env,  # noqa: F401  (fixture)
)

from valueflows_node.app.main import app


@pytest.fixture
def client(vf_env):
    with TestClient(app) as c:
        yield c


LISTING_BODY = {
    "listing_type": "offer",
    "resource_spec_id": "spec:tomatoes",
    "quantity": 5.0,
    "unit": "lbs",
}


def _stored(vf_env, lid):
    return fetch_rows(
        vf_env, "SELECT agent_id, anonymous FROM listings WHERE id = ?", (lid,)
    )


def test_post_requires_token(client, vf_env):
    """No Authorization header -> 401, nothing stored."""
    seed_resource_spec(vf_env, "spec:tomatoes", "food")
    resp = client.post(
        "/vf/listings", json={**LISTING_BODY, "agent_id": "agent:mallory"}
    )
    assert resp.status_code == 401, (
        f"anonymous POST must be 401, got {resp.status_code}: {resp.text}"
    )
    assert fetch_rows(vf_env, "SELECT id FROM listings") == []


def test_user_cannot_post_as_other_agent(client, vf_env):
    """User A posting agent_id=B -> 403, or the row is stored as A (never B)."""
    user_a, token_a = register_user("Alice")
    user_b, _ = register_user("Bob")
    seed_agent(vf_env, user_a.id, "Alice")
    seed_agent(vf_env, user_b.id, "Bob")
    seed_resource_spec(vf_env, "spec:tomatoes", "food")

    resp = client.post(
        "/vf/listings",
        json={**LISTING_BODY, "agent_id": user_b.id},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    if resp.status_code == 403:
        assert fetch_rows(vf_env, "SELECT id FROM listings") == []
    else:
        assert resp.status_code == 200, resp.text
        lid = resp.json()["id"]
        rows = _stored(vf_env, lid)
        assert len(rows) == 1
        assert rows[0]["agent_id"] == user_a.id, (
            "listing must be attributed to the authenticated user, not the body"
        )


def test_user_posts_as_themselves(client, vf_env):
    """No agent_id in the body: the session supplies the identity."""
    user_a, token_a = register_user("Alice")
    seed_agent(vf_env, user_a.id, "Alice")
    seed_resource_spec(vf_env, "spec:tomatoes", "food")

    resp = client.post(
        "/vf/listings",
        json=LISTING_BODY,
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert resp.status_code == 200, resp.text
    lid = resp.json()["id"]
    rows = _stored(vf_env, lid)
    assert len(rows) == 1
    assert rows[0]["agent_id"] == user_a.id
    assert rows[0]["anonymous"] == 0


def test_anonymous_gift_is_never_attributed(client, vf_env):
    """anonymous=True means agent_id=None in the DB, even when the body
    names an agent (a client must not be able to un-anonymize a gift)."""
    user_a, token_a = register_user("Alice")
    seed_agent(vf_env, user_a.id, "Alice")
    seed_resource_spec(vf_env, "spec:tomatoes", "food")

    resp = client.post(
        "/vf/listings",
        json={**LISTING_BODY, "anonymous": True, "agent_id": user_a.id},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert resp.status_code == 200, resp.text
    lid = resp.json()["id"]
    rows = _stored(vf_env, lid)
    assert len(rows) == 1
    assert rows[0]["anonymous"] == 1
    assert rows[0]["agent_id"] is None
