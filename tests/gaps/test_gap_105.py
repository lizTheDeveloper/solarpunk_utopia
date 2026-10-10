"""
GAP-105 acceptance test: Vouch Revocation Cooloff (48h grace period).

Root cause under test:
- app/api/vouch.py computed `datetime.now(UTC)` in revoke_vouch but never
  imported UTC -> NameError -> 500 for every revocation.
- RevocationRequest.reason was a required str, so a no-reason revocation
  (the whole point of the 48h grace for mistakes/coercion) was rejected
  with 422 before the endpoint even ran.

Passes when:
1. POST /vouch/ creates a vouch; immediately POST /vouch/revoke with
   {"vouch_id": <id>, "reason": null} returns 200 with success=true and
   cooloff=true, and GET /vouch/given shows the vouch as revoked.
2. A vouch older than the cooloff window cannot be revoked without a
   reason (400), but can with one (200, cooloff=false).
"""

import os
import sqlite3
import pytest
from datetime import datetime, timedelta, UTC
from fastapi.testclient import TestClient

from app.main import app
from app.auth.middleware import get_current_user
from app.auth.models import User
from app.database.vouch_repository import VouchRepository
from app.models.vouch import MIN_KNOWN_HOURS, VOUCH_COOLOFF_HOURS

VOUCHER = "alice"
VOUCHEE = "bob"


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
    repo.add_genesis_node(VOUCHER, added_by="bootstrap")  # trust 1.0
    # GAP-104: alice has known bob for 25h, so the vouch below is allowed
    repo.record_interaction(
        VOUCHER, VOUCHEE, at=datetime.now(UTC) - timedelta(hours=MIN_KNOWN_HOURS + 1)
    )

    app.dependency_overrides[get_current_user] = lambda: User(
        id=VOUCHER, name=VOUCHER, created_at=datetime.now(UTC)
    )
    client = TestClient(app)
    yield client, repo, db_path
    app.dependency_overrides.pop(get_current_user, None)


def _create_vouch(client, headers):
    resp = client.post(
        "/vouch/",
        json={"vouchee_id": VOUCHEE, "context": "met_in_person"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def test_revoke_within_cooloff_without_reason(vouch_env):
    """A no-reason revocation within 48h must succeed with cooloff=true
    and the vouch must show as revoked in GET /vouch/given."""
    client, repo, _ = vouch_env
    headers = _csrf(client)
    vouch_id = _create_vouch(client, headers)

    resp = client.post(
        "/vouch/revoke",
        json={"vouch_id": vouch_id, "reason": None},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["cooloff"] is True
    assert body["vouch_id"] == vouch_id

    given = client.get("/vouch/given", headers=headers)
    assert given.status_code == 200
    entries = [v for v in given.json() if v["id"] == vouch_id]
    assert len(entries) == 1
    assert entries[0]["revoked"] is True

    assert repo.get_vouch(vouch_id).revoked is True


def test_revoke_after_cooloff_requires_reason(vouch_env):
    """After the 48h window, revocation without a reason must be rejected
    (400) and with a reason must succeed (cooloff=false)."""
    client, repo, db_path = vouch_env
    headers = _csrf(client)
    vouch_id = _create_vouch(client, headers)

    # Age the vouch past the cooloff window
    old = (datetime.now(UTC) - timedelta(hours=VOUCH_COOLOFF_HOURS + 24)).isoformat()
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE vouches SET created_at = ? WHERE id = ?", (old, vouch_id))
    conn.commit()
    conn.close()

    resp = client.post(
        "/vouch/revoke",
        json={"vouch_id": vouch_id, "reason": None},
        headers=headers,
    )
    assert resp.status_code == 400, resp.text
    assert "reason" in resp.json()["detail"].lower()

    # Vouch must still be active
    assert repo.get_vouch(vouch_id).revoked is False

    resp = client.post(
        "/vouch/revoke",
        json={"vouch_id": vouch_id, "reason": "infiltrator detected"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["cooloff"] is False

    assert repo.get_vouch(vouch_id).revoked is True
