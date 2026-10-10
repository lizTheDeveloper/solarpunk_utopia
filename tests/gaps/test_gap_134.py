"""GAP-134 acceptance test: campaign creation enforces real steward
verification through the app's actual auth + trust wiring.

Root cause under test (regression left by the GAP-134 fix commit e7a3ae9):
- app/api/economic_withdrawal.py create_campaign (docstring: "stewards only")
  still called `await require_steward(user_id)` inline, with user_id coming
  from Depends(get_current_user). require_steward is a 2-arg FastAPI
  dependency (user, trust_service=Depends(get_trust_service)); the direct
  call left trust_service bound to an unresolved Depends object, so every
  POST /api/economic-withdrawal/campaigns/create returned 500
  (AttributeError: 'Depends' object has no attribute
  'compute_trust_score') and steward verification never executed.

This test drives the real app (app.main.app) with the real WebOfTrustService
and real session-token auth:
- a genesis user (computed trust 1.0 >= 0.9) creates a campaign -> 2xx
- a user one vouch hop from genesis (computed trust 0.8 < 0.9) -> 403
  "Steward access required"
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.economic_withdrawal import get_economic_withdrawal_service
from app.auth.middleware import get_vouch_repo
from app.database.vouch_repository import VouchRepository
from app.services.economic_withdrawal_service import EconomicWithdrawalService
from app.services.web_of_trust_service import WebOfTrustService
from tests.conftest import init_test_db
from tests.gaps.helpers import seed_app_db

STEWARD_USER = "u1"  # seeded as a genesis node -> computed trust 1.0
REGULAR_USER = "u2"  # vouched by the steward -> computed trust 0.8


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


def campaign_body() -> dict:
    now = datetime.now(timezone.utc)
    return {
        "campaign_type": "amazon_exit",
        "name": "No Amazon November",
        "description": "Redirect holiday spending to local cooperatives",
        "target_corporation": "Amazon",
        "target_category": "ecommerce",
        "network_wide": True,
        "threshold_participants": 3,
        "pledge_deadline": (now + timedelta(days=7)).isoformat(),
        "campaign_start": (now + timedelta(days=8)).isoformat(),
        "campaign_end": (now + timedelta(days=60)).isoformat(),
    }


@pytest.fixture()
def real_app_client(tmp_path, monkeypatch):
    """Real app with real auth (session tokens) and real trust computation
    (genesis node + one vouch hop in a temp vouch database)."""
    auth_db = str(tmp_path / "app.db")
    tokens = seed_app_db(auth_db, members=(STEWARD_USER, REGULAR_USER))
    monkeypatch.setenv("DB_PATH", auth_db)

    trust_db = str(tmp_path / "trust.db")
    seed_repo = VouchRepository(trust_db)
    seed_repo.add_genesis_node(STEWARD_USER)
    seed_repo.create_vouch(STEWARD_USER, REGULAR_USER, "met_in_person")

    # Prove the real trust service computes the scores the test relies on
    trust = WebOfTrustService(VouchRepository(trust_db))
    assert trust.compute_trust_score(STEWARD_USER).computed_trust >= 0.9
    assert trust.compute_trust_score(REGULAR_USER).computed_trust < 0.9

    campaigns_db = str(tmp_path / "campaigns.db")
    init_test_db(campaigns_db)

    app.dependency_overrides[get_vouch_repo] = lambda: VouchRepository(trust_db)
    app.dependency_overrides[get_economic_withdrawal_service] = (
        lambda: EconomicWithdrawalService(db_path=campaigns_db)
    )
    try:
        yield TestClient(app), tokens
    finally:
        app.dependency_overrides.clear()


def test_steward_can_create_campaign(real_app_client):
    """Genesis user (trust 1.0) POSTs a valid CreateCampaignRequest -> 2xx
    and the campaign is really created (visible in the active list)."""
    client, tokens = real_app_client
    headers = {**_csrf(client), "Authorization": f"Bearer {tokens[STEWARD_USER]}"}

    resp = client.post(
        "/api/economic-withdrawal/campaigns/create", json=campaign_body(), headers=headers
    )
    assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.text}"
    campaign_id = resp.json()["campaign_id"]

    active = client.get(
        "/api/economic-withdrawal/campaigns/active",
        headers={"Authorization": f"Bearer {tokens[STEWARD_USER]}"},
    )
    assert active.status_code == 200, f"active list failed: {active.text}"
    assert campaign_id in [c["id"] for c in active.json()["campaigns"]]


def test_non_steward_is_rejected_with_403(real_app_client):
    """User with trust 0.8 (< 0.9, not genesis) -> 403 with
    'Steward access required', no campaign created."""
    client, tokens = real_app_client
    headers = {**_csrf(client), "Authorization": f"Bearer {tokens[REGULAR_USER]}"}

    resp = client.post(
        "/api/economic-withdrawal/campaigns/create", json=campaign_body(), headers=headers
    )
    assert resp.status_code == 403, f"expected 403, got {resp.status_code}: {resp.text}"
    assert "Steward access required" in resp.json()["detail"]
