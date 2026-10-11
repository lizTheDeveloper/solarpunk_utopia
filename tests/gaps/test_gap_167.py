"""GAP-167 acceptance: PATCH /vf/matches/{id}/approve must require auth and
take the approving party from the session, never from a query parameter.

Triage acceptance:
- PATCH approve: 401 without token
- non-participant 403 and provider_approved stays false

Plus: a participant can approve and the approval is recorded under the
session identity (provider or receiver, whichever matches).
"""
import sqlite3

import pytest
from fastapi.testclient import TestClient

from tests.gaps.support import fetch_rows, register_user, vf_env  # noqa: F401  (fixture)

from valueflows_node.app.main import app

MATCH_ID = "match:gap167"


@pytest.fixture
def env(vf_env):
    """Users + a suggested match: Alice is provider, Bob is receiver."""
    alice, token_a = register_user("Alice")
    bob, token_b = register_user("Bob")
    mallory, token_m = register_user("Mallory")

    conn = sqlite3.connect(vf_env["vf_db_path"])
    try:
        conn.execute(
            """INSERT INTO matches
               (id, offer_id, need_id, provider_id, receiver_id, status,
                provider_approved, receiver_approved, proposed_quantity,
                proposed_unit, created_at)
               VALUES (?, 'offer:gap167', 'need:gap167', ?, ?, 'suggested',
                       0, 0, 5.0, 'lbs', '2026-01-01T00:00:00')""",
            (MATCH_ID, alice.id, bob.id),
        )
        conn.commit()
    finally:
        conn.close()

    with TestClient(app) as client:
        yield {
            "vf_env": vf_env,
            "client": client,
            "provider": (alice, token_a),
            "receiver": (bob, token_b),
            "outsider": (mallory, token_m),
        }


def _approvals(env):
    row = fetch_rows(
        env["vf_env"],
        "SELECT provider_approved, receiver_approved, status FROM matches WHERE id = ?",
        (MATCH_ID,),
    )[0]
    return row["provider_approved"], row["receiver_approved"], row["status"]


def test_approve_without_token_is_401(env):
    """No Authorization header -> 401, nothing approved."""
    resp = env["client"].patch(
        f"/vf/matches/{MATCH_ID}/approve", params={"agent_id": "agent:anyone"}
    )
    assert resp.status_code == 401, (
        f"anonymous approve must be 401, got {resp.status_code}: {resp.text}"
    )
    assert _approvals(env) == (0, 0, "suggested")


def test_outsider_cannot_approve_even_claiming_a_participant(env):
    """Non-participant gets 403; a query agent_id naming a real participant
    must not grant approval, and no approval flags change."""
    _, token = env["outsider"]
    resp = env["client"].patch(
        f"/vf/matches/{MATCH_ID}/approve",
        params={"agent_id": env["provider"][0].id},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403, (
        f"non-participant approve must be 403, got {resp.status_code}: {resp.text}"
    )
    assert _approvals(env) == (0, 0, "suggested")


def test_provider_approves_as_themselves(env):
    """The provider's own token sets provider_approved (no agent_id needed)."""
    user, token = env["provider"]
    resp = env["client"].patch(
        f"/vf/matches/{MATCH_ID}/approve",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    assert _approvals(env) == (1, 0, "suggested")


def test_both_participants_approving_marks_match_accepted(env):
    """Provider then receiver -> both flags set and status accepted."""
    _, token_a = env["provider"]
    _, token_b = env["receiver"]
    r1 = env["client"].patch(
        f"/vf/matches/{MATCH_ID}/approve",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert r1.status_code == 200, r1.text
    r2 = env["client"].patch(
        f"/vf/matches/{MATCH_ID}/approve",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert r2.status_code == 200, r2.text
    assert _approvals(env) == (1, 1, "accepted")
