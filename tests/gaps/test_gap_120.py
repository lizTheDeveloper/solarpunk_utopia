"""GAP-120 acceptance test: campaign creation must actually enforce steward
verification.

Root cause under test:
- create_campaign (app/api/economic_withdrawal.py) declared
  `user_id: str = Depends(get_current_user)` and then called
  `await require_steward(user_id)` directly in the handler body.
  require_steward is a FastAPI DI dependency whose trust_service parameter
  defaults to `Depends(get_trust_service)`; called directly, that default
  stays an unresolved Depends object, so the handler crashed with
  `AttributeError: 'Depends' object has no attribute 'compute_trust_score'`
  -> HTTP 500 for every caller. Steward verification never ran and no one
  (steward or not) could create a campaign.

Passes when the endpoint uses the real require_steward dependency:
a low-trust caller gets 403 "Steward access required" and a steward-trust
caller creates the campaign, which then appears in the active list.
"""

from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.economic_withdrawal import (
    get_economic_withdrawal_service,
    router,
)
from app.auth.middleware import get_current_user, get_trust_service
from app.auth.models import User
from app.models.vouch import TrustScore
from app.services.economic_withdrawal_service import EconomicWithdrawalService
from tests.conftest import init_test_db

FIXED_USER = User(
    id="steward-user",
    name="Steward",
    created_at=datetime.now(timezone.utc),
)


class StubTrustService:
    """Trust service stub pinned to one score (acceptance: override
    get_trust_service with a stub whose compute_trust_score returns a
    fixed TrustScore)."""

    def __init__(self, computed_trust: float):
        self.computed_trust = computed_trust

    def compute_trust_score(self, user_id: str, force_recompute: bool = False) -> TrustScore:
        return TrustScore(user_id=user_id, computed_trust=self.computed_trust)


def make_client(trust: float, db_path: str) -> TestClient:
    test_app = FastAPI()
    test_app.include_router(router)
    test_app.dependency_overrides[get_current_user] = lambda: FIXED_USER
    test_app.dependency_overrides[get_trust_service] = lambda: StubTrustService(trust)
    test_app.dependency_overrides[get_economic_withdrawal_service] = (
        lambda: EconomicWithdrawalService(db_path=db_path)
    )
    return TestClient(test_app)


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


def test_low_trust_user_is_rejected_with_403(tmp_path):
    """Trust 0.5 (< 0.9) must be rejected with 403, not crash with 500."""
    db_path = str(tmp_path / "campaigns.db")
    init_test_db(db_path)
    client = make_client(trust=0.5, db_path=db_path)

    resp = client.post("/api/economic-withdrawal/campaigns/create", json=campaign_body())

    assert resp.status_code == 403, f"expected 403, got {resp.status_code}: {resp.text}"
    assert "Steward access required" in resp.json()["detail"]


def test_high_trust_user_creates_campaign_visible_in_active_list(tmp_path):
    """Trust 0.95 (>= 0.9) must succeed (2xx) and the created campaign must
    appear in GET /campaigns/active."""
    db_path = str(tmp_path / "campaigns.db")
    init_test_db(db_path)
    client = make_client(trust=0.95, db_path=db_path)

    resp = client.post("/api/economic-withdrawal/campaigns/create", json=campaign_body())
    assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.text}"
    campaign_id = resp.json()["campaign_id"]

    active = client.get("/api/economic-withdrawal/campaigns/active")
    assert active.status_code == 200, f"active list failed: {active.text}"
    ids = [c["id"] for c in active.json()["campaigns"]]
    assert campaign_id in ids
