"""
GAP-104 acceptance test: Vouch Cooling Period (24 hours minimum).

Root cause under test:
- MIN_KNOWN_HOURS (24) existed in app/models/vouch.py and was imported by
  WebOfTrustService.get_vouch_eligibility, but the check was explicitly
  skipped ("TODO: Implement interaction tracking table and check here"), so
  get_vouch_eligibility returned can_vouch=True unconditionally and a
  high-trust user could vouch for a brand-new user immediately.
- No interaction tracking table existed anywhere in the vouch repository.

Passes when:
1. A voucher with trust >= 0.7 (genesis node) who has NO recorded
   interaction with a vouchee gets 403 from POST /vouch/ with a reason
   mentioning the 24h minimum, and no vouch is created.
2. Once an interaction 25h old is recorded between the same two users,
   the same POST returns 200 and the vouch exists.
3. A vouchee first interacted with only 1h ago is still blocked (403).
"""

import pytest
from datetime import datetime, timedelta, UTC
from fastapi.testclient import TestClient

from app.main import app
from app.auth.middleware import get_current_user
from app.auth.models import User
from app.database.vouch_repository import VouchRepository
from app.models.vouch import MIN_KNOWN_HOURS, TRUST_ATTENUATION

VOUCHER = "alice"
VOUCHEE = "bob"
FRESH_VOUCHEE = "carol"


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


@pytest.fixture
def vouch_env(tmp_path, monkeypatch):
    """Real app DB (via DATABASE_PATH) with a genesis-node voucher."""
    db_path = str(tmp_path / "vouch.db")
    monkeypatch.setenv("DATABASE_PATH", db_path)
    repo = VouchRepository(db_path)
    repo.add_genesis_node(VOUCHER, added_by="bootstrap")  # trust 1.0 >= 0.7

    app.dependency_overrides[get_current_user] = lambda: User(
        id=VOUCHER, name=VOUCHER, created_at=datetime.now(UTC)
    )
    client = TestClient(app)
    yield client, repo
    app.dependency_overrides.pop(get_current_user, None)


def test_no_interaction_cannot_vouch(vouch_env):
    """POST /vouch/ for a user with no recorded interaction must be 403
    with a reason mentioning the 24h minimum, and must not create a vouch."""
    client, repo = vouch_env
    headers = _csrf(client)

    # Sanity: voucher has full trust, so this is not a trust-threshold failure
    assert repo.is_genesis_node(VOUCHER)

    resp = client.post(
        "/vouch/",
        json={"vouchee_id": VOUCHEE, "context": "met_in_person"},
        headers=headers,
    )
    assert resp.status_code == 403, resp.text
    detail = resp.json()["detail"]
    assert str(MIN_KNOWN_HOURS) in detail, detail
    assert "hours" in detail, detail

    # No vouch may have been created
    assert repo.get_vouches_by_user(VOUCHER) == []
    assert repo.get_vouches_for_user(VOUCHEE) == []
    assert repo.get_first_interaction(VOUCHER, VOUCHEE) is None

    # The eligibility endpoint must agree
    eligibility = client.get(f"/vouch/eligibility/{VOUCHEE}", headers=headers)
    assert eligibility.status_code == 200
    body = eligibility.json()
    assert body["can_vouch"] is False
    assert str(MIN_KNOWN_HOURS) in body["reason"]


def test_interaction_25h_ago_allows_vouch(vouch_env):
    """After a 25h-old interaction is recorded, the same POST returns 200
    and the vouch is created with correct trust propagation."""
    client, repo = vouch_env
    headers = _csrf(client)

    repo.record_interaction(
        VOUCHER, VOUCHEE, at=datetime.now(UTC) - timedelta(hours=MIN_KNOWN_HOURS + 1)
    )

    resp = client.post(
        "/vouch/",
        json={"vouchee_id": VOUCHEE, "context": "met_in_person"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    vouch = resp.json()
    assert vouch["voucher_id"] == VOUCHER
    assert vouch["vouchee_id"] == VOUCHEE
    assert vouch["revoked"] is False

    # Vouch persisted and vouchee trust propagated (1 hop from genesis)
    given = repo.get_vouches_by_user(VOUCHER)
    assert len(given) == 1 and given[0].id == vouch["id"]

    status = client.get(f"/vouch/status/{VOUCHEE}", headers=headers)
    assert status.status_code == 200
    assert abs(status.json()["computed_trust"] - TRUST_ATTENUATION) < 0.01


def test_interaction_1h_ago_still_blocked(vouch_env):
    """A user first interacted with only 1h ago must remain blocked (403)."""
    client, repo = vouch_env
    headers = _csrf(client)

    repo.record_interaction(
        VOUCHER, FRESH_VOUCHEE, at=datetime.now(UTC) - timedelta(hours=1)
    )

    resp = client.post(
        "/vouch/",
        json={"vouchee_id": FRESH_VOUCHEE, "context": "met_at_workshop"},
        headers=headers,
    )
    assert resp.status_code == 403, resp.text
    detail = resp.json()["detail"]
    assert str(MIN_KNOWN_HOURS) in detail, detail
    assert repo.get_vouches_by_user(VOUCHER) == []


def test_first_interaction_is_earliest():
    """record_interaction keeps the earliest timestamp for a pair."""
    import os
    import tempfile

    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        repo = VouchRepository(path)
        later = datetime.now(UTC) - timedelta(hours=2)
        repo.record_interaction("u1", "u2", at=later)
        earliest = datetime.now(UTC) - timedelta(hours=30)
        repo.record_interaction("u1", "u2", at=earliest)

        first = repo.get_first_interaction("u1", "u2")
        assert first == earliest
        # Order of the pair must not matter
        assert repo.get_first_interaction("u2", "u1") == earliest
    finally:
        os.unlink(path)
