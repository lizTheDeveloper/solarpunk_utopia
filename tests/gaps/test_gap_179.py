"""
GAP-179 acceptance test: the governance API must use real auth — no
hardcoded "current-user-id"/"moderator-user-id" stubs.

Triage acceptance (pytest against the real app with a seeded auth service):
  (1) POST /api/governance/votes/{session_id}/cast with no Authorization
      header returns 401 and the vote session's votes list is unchanged
      (previously: 200 and a vote recorded under 'current-user-id').
  (2) POST .../extend and POST .../send-check-in with a valid session token
      for a user whose computed trust score is < 0.9 return 403
      (previously extend returned 200 because require_moderator
      unconditionally returned 'moderator-user-id').
  (3) With a valid token for a user with trust >= 0.9 the same endpoints
      return 200 and record the real user id (not 'moderator-user-id'):
      the vote is cast under the caller's real id, the extension is
      recorded with extended_by = caller, and the outreach row is recorded
      with sent_by = caller.
"""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.auth.middleware import get_vouch_repo
from app.database.vouch_repository import VouchRepository
from app.main import app
from app.services.web_of_trust_service import WebOfTrustService

from tests.gaps.helpers import seed_app_db

STEWARD_USER = "u1"  # genesis node -> computed trust 1.0
REGULAR_USER = "u2"  # one vouch hop from genesis -> computed trust 0.8


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


@pytest.fixture()
def governance_client(tmp_path, monkeypatch):
    """Real app with real session-token auth and real trust computation
    (genesis steward u1, one-hop regular user u2)."""
    auth_db = str(tmp_path / "app.db")
    tokens = seed_app_db(auth_db, cell_id="cell-1", members=(STEWARD_USER, REGULAR_USER))
    monkeypatch.setenv("DB_PATH", auth_db)

    trust_db = str(tmp_path / "trust.db")
    seed_repo = VouchRepository(trust_db)
    seed_repo.add_genesis_node(STEWARD_USER)
    seed_repo.create_vouch(STEWARD_USER, REGULAR_USER, "met_in_person")

    trust = WebOfTrustService(VouchRepository(trust_db))
    assert trust.compute_trust_score(STEWARD_USER).computed_trust >= 0.9
    assert trust.compute_trust_score(REGULAR_USER).computed_trust < 0.9

    app.dependency_overrides[get_vouch_repo] = lambda: VouchRepository(trust_db)
    try:
        yield TestClient(app), tokens, auth_db
    finally:
        app.dependency_overrides.clear()


def _make_session(client, headers) -> dict:
    r = client.post(
        "/api/governance/votes/create",
        json={"proposal_id": "p179", "cell_id": "cell-1"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_stub_auth_dependencies_are_removed():
    """The hardcoded stubs must be gone from the governance API module."""
    import app.api.governance as gov

    assert not hasattr(gov, "require_moderator"), "require_moderator stub still present"
    assert not hasattr(gov, "get_current_user"), "get_current_user stub still present"


def test_cast_without_auth_returns_401_and_votes_unchanged(governance_client):
    """No Authorization header -> 401, and no vote is recorded (the old
    stub would have recorded one under 'current-user-id')."""
    client, tokens, _ = governance_client
    csrf = _csrf(client)
    h1 = {**csrf, "Authorization": f"Bearer {tokens[STEWARD_USER]}"}
    session = _make_session(client, h1)
    sid = session["id"]

    # CSRF token present, Authorization absent: tests auth, not CSRF.
    r = client.post(
        f"/api/governance/votes/{sid}/cast", json={"choice": "yes"}, headers=csrf
    )
    assert r.status_code == 401, f"expected 401, got {r.status_code}: {r.text}"

    r = client.get(f"/api/governance/votes/{sid}", headers=h1)
    assert r.status_code == 200, r.text
    assert r.json()["votes"] == {}, "anonymous request must not record a vote"


def test_low_trust_user_gets_403_on_extend_and_check_in(governance_client):
    """A user with computed trust 0.8 (< 0.9) must be rejected with 403 on
    both steward actions, and the session must be unchanged."""
    client, tokens, _ = governance_client
    csrf = _csrf(client)
    h1 = {**csrf, "Authorization": f"Bearer {tokens[STEWARD_USER]}"}
    h2 = {**csrf, "Authorization": f"Bearer {tokens[REGULAR_USER]}"}
    session = _make_session(client, h1)
    sid = session["id"]
    original_closes = session["closes_at"]

    r = client.post(
        f"/api/governance/votes/{sid}/extend",
        json={"additional_hours": 12},
        headers=h2,
    )
    assert r.status_code == 403, f"expected 403, got {r.status_code}: {r.text}"
    assert "Steward access required" in r.json()["detail"]

    r = client.post(f"/api/governance/votes/{sid}/send-check-in", headers=h2)
    assert r.status_code == 403, f"expected 403, got {r.status_code}: {r.text}"

    r = client.get(f"/api/governance/votes/{sid}", headers=h1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["extended_count"] == 0
    assert body["closes_at"] == original_closes


def test_high_trust_user_gets_200_and_real_user_id_is_recorded(governance_client):
    """The steward (trust 1.0) gets 200, and the actions are recorded
    under the caller's real user id — not 'moderator-user-id'."""
    client, tokens, auth_db = governance_client
    csrf = _csrf(client)
    h1 = {**csrf, "Authorization": f"Bearer {tokens[STEWARD_USER]}"}
    session = _make_session(client, h1)
    sid = session["id"]

    # Extend: recorded with the real steward id
    r = client.post(
        f"/api/governance/votes/{sid}/extend",
        json={"additional_hours": 12},
        headers=h1,
    )
    assert r.status_code == 200, f"expected 200, got {r.status_code}: {r.text}"
    body = r.json()
    assert body["extended_count"] == 1
    assert body["extended_by"] == STEWARD_USER
    assert body["extended_by"] != "moderator-user-id"

    # Cast: recorded under the real caller id
    r = client.post(
        f"/api/governance/votes/{sid}/cast", json={"choice": "yes"}, headers=h1
    )
    assert r.status_code == 200, f"expected 200, got {r.status_code}: {r.text}"
    assert r.json()["votes"] == {STEWARD_USER: "yes"}
    assert "current-user-id" not in r.json()["votes"]

    # Check-in: the outreach row records the real sender
    r = client.post(f"/api/governance/votes/{sid}/send-check-in", headers=h1)
    assert r.status_code == 200, f"expected 200, got {r.status_code}: {r.text}"
    assert r.json()["delivery"]["status"] == "queued"

    conn = sqlite3.connect(auth_db)
    row = conn.execute(
        "SELECT sent_by FROM vote_outreach WHERE vote_session_id = ?", (sid,)
    ).fetchone()
    conn.close()
    assert row is not None, "outreach record missing"
    assert row[0] == STEWARD_USER
    assert row[0] != "moderator-user-id"
