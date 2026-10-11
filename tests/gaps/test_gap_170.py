"""
GAP-170 acceptance test: the vote check-in must actually deliver a
notification to every silent voter — not just write an ephemeral outreach
row and tell the moderator "sent".

Triage acceptance:
  1. Service level: a GovernanceService whose __init__ accepts a
     notification delivery dependency (a fake with
     `async def send_batch(user_ids, message, type)` recording calls).
     `await service.send_gentle_check_in(session_id, moderator_id)` must
     record exactly one delivery per silent voter: user_ids ==
     session.silent_voters, the check-in message text, type 'gentle_reminder'.
     Fails today: GovernanceService.__init__ only takes `repo`; there is no
     send_batch anywhere, so no delivery is recorded.
  2. API level: POST /api/governance/votes/{session_id}/send-check-in on the
     real app must leave a gentle_reminder notification entry in every
     silent voter's notification store (the DTN outbox, one signed bundle
     per voter via BundleService). Fails today: nothing is enqueued and the
     response claims delivery.
  3. Honesty: with no notification transport configured the service must
     report delivery as 'unavailable' — never a fake success.
"""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.auth.middleware import get_vouch_repo
from app.database.governance_repository import GovernanceRepository
from app.database.vouch_repository import VouchRepository
from app.main import app
from app.models.governance import VoteChoice
from app.services.governance_service import GovernanceService
from app.services.web_of_trust_service import WebOfTrustService

from tests.conftest import init_test_db
from tests.gaps.helpers import seed_app_db


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


class FakeNotificationService:
    """In-test fake of the notification delivery dependency interface."""

    def __init__(self):
        self.calls = []

    async def send_batch(self, user_ids, message, type):
        self.calls.append(
            {"user_ids": list(user_ids), "message": message, "type": type}
        )
        return {
            "status": "queued",
            "delivered_to": list(user_ids),
            "bundle_ids": {u: f"b:fake:{u}" for u in user_ids},
            "reason": None,
        }


@pytest.mark.asyncio
async def test_send_gentle_check_in_records_one_delivery_per_silent_voter(tmp_path):
    """The service must hand every silent voter to the notification
    dependency with the check-in message and the gentle_reminder type."""
    db_path = str(tmp_path / "gov.db")
    init_test_db(db_path)
    repo = GovernanceRepository(db_path)
    fake = FakeNotificationService()

    service = GovernanceService(repo, notifications=fake)

    async def fake_members(cell_id):
        return ["alice", "bob", "carol"]

    service._get_cell_members = fake_members

    session = await service.create_vote(proposal_id="p170", cell_id="cell-170")
    session = await service.cast_vote(session.id, "alice", VoteChoice.YES)
    silent = session.silent_voters
    assert silent == ["bob", "carol"]  # 2+ silent voters

    outreach = await service.send_gentle_check_in(
        session_id=session.id, moderator_id="facilitator"
    )

    # Exactly one delivery covering exactly the silent voters
    assert len(fake.calls) == 1, f"expected 1 delivery, got {len(fake.calls)}"
    call = fake.calls[0]
    assert call["user_ids"] == silent
    assert call["type"] == "gentle_reminder"
    assert call["message"] == outreach.message
    assert "No pressure" in call["message"]


@pytest.mark.asyncio
async def test_check_in_without_transport_reports_unavailable(tmp_path):
    """No notification transport configured -> honest 'unavailable', not a
    fake success."""
    db_path = str(tmp_path / "gov2.db")
    init_test_db(db_path)
    repo = GovernanceRepository(db_path)
    service = GovernanceService(repo)

    async def fake_members(cell_id):
        return ["alice", "bob"]

    service._get_cell_members = fake_members
    session = await service.create_vote(proposal_id="p170b", cell_id="cell-170b")

    outreach = await service.send_gentle_check_in(
        session_id=session.id, moderator_id="facilitator"
    )

    assert outreach.delivery is not None
    assert outreach.delivery["status"] == "unavailable"
    assert outreach.delivery["delivered_to"] == []
    assert outreach.delivery["reason"]


@pytest.fixture()
def app_client(tmp_path, monkeypatch):
    """Real app.main.app with real auth (session tokens) and real trust
    (u1 = genesis steward, trust 1.0; u2 = one hop, trust 0.8)."""
    auth_db = str(tmp_path / "app.db")
    tokens = seed_app_db(auth_db, cell_id="cell-1", members=("u1", "u2"))
    monkeypatch.setenv("DB_PATH", auth_db)

    trust_db = str(tmp_path / "trust.db")
    seed_repo = VouchRepository(trust_db)
    seed_repo.add_genesis_node("u1")
    seed_repo.create_vouch("u1", "u2", "met_in_person")

    trust = WebOfTrustService(VouchRepository(trust_db))
    assert trust.compute_trust_score("u1").computed_trust >= 0.9

    app.dependency_overrides[get_vouch_repo] = lambda: VouchRepository(trust_db)
    try:
        yield TestClient(app), tokens, auth_db
    finally:
        app.dependency_overrides.clear()


def test_send_check_in_delivers_a_notification_bundle_per_silent_voter(app_client):
    """POST send-check-in must enqueue one signed DTN notification bundle in
    the outbox per silent voter, and the response must report the real
    delivery state (queued) instead of an unconditional 'sent'."""
    client, tokens, auth_db = app_client
    csrf = _csrf(client)
    h1 = {**csrf, "Authorization": f"Bearer {tokens['u1']}"}

    r = client.post(
        "/api/governance/votes/create",
        json={"proposal_id": "p170c", "cell_id": "cell-1"},
        headers=h1,
    )
    assert r.status_code == 200, r.text
    session = r.json()
    silent = session["eligible_voters"]  # nobody voted yet
    assert len(silent) >= 2

    r = client.post(f"/api/governance/votes/{session['id']}/send-check-in", headers=h1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    assert body["sent_to_count"] == len(silent)
    assert body["delivery"]["status"] == "queued"
    assert set(body["delivery"]["delivered_to"]) == set(silent)

    # Every silent voter's notification store (DTN outbox) holds exactly one
    # gentle_reminder entry addressed to them.
    conn = sqlite3.connect(auth_db)
    rows = conn.execute(
        "SELECT tags, payload FROM bundles WHERE queue = 'outbox'"
    ).fetchall()
    conn.close()

    per_user = {user: [] for user in silent}
    for tags_json, payload_json in rows:
        payload = json.loads(payload_json)
        if payload.get("notification_type") != "gentle_reminder":
            continue
        recipient = payload.get("recipient_id")
        if recipient in per_user:
            per_user[recipient].append(
                (json.loads(tags_json), payload)
            )

    for user in silent:
        entries = per_user[user]
        assert len(entries) == 1, (
            f"expected exactly 1 gentle_reminder for {user}, "
            f"got {len(entries)}"
        )
        tags, payload = entries[0]
        assert f"user:{user}" in tags
        assert "gentle_reminder" in tags
        assert "No pressure" in payload["message"]
