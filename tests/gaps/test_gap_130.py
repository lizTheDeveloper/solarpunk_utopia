"""GAP-130 acceptance test: POST /api/rapid-response/alerts/trigger must
actually work for a logged-in caller.

Acceptance (from triage):
- valid token -> 200 (alert created) or 403 (insufficient trust), never 500
- no token -> 401

The route must derive the caller from the session token (require_user_id /
require_auth), compute the caller's real trust score from the Web of Trust,
create the alert through the real service, and propagate it through the real
bundle queue (global DB from DB_PATH).
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api.rapid_response import get_rapid_response_service, get_trust_service
from app.database.rapid_response_repository import RapidResponseRepository
from app.database.vouch_repository import VouchRepository
from app.services.rapid_response_service import RapidResponseService
from app.services.web_of_trust_service import WebOfTrustService
from tests.conftest import init_test_db
from tests.gaps.helpers import seed_app_db

HIGH_TRUST = "u1"    # genesis node -> computed trust 1.0
MID_TRUST = "u2"     # vouched by genesis -> computed trust ~0.8
NO_CHAIN = "u3"      # no vouch chain -> computed trust 0.0

CELL_ID = "cell-1"


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


def _trigger_body(level: str = "watch") -> dict:
    return {
        "alert_type": "ice_raid",
        "alert_level": level,
        "cell_id": CELL_ID,
        "location_hint": "7th & Main, downtown",
        "description": "Situational awareness alert (test)",
        "people_affected": 1,
    }


@pytest.fixture()
def rapid_client(tmp_path, monkeypatch):
    """Real app with real session-token auth, real trust computation and a
    temp rapid-response database (all migrations applied).

    Yields (TestClient, tokens, rapid_db_path).
    """
    auth_db = str(tmp_path / "app.db")
    tokens = seed_app_db(auth_db, members=(HIGH_TRUST, MID_TRUST, NO_CHAIN))
    monkeypatch.setenv("DB_PATH", auth_db)

    rapid_db = str(tmp_path / "rapid.db")
    init_test_db(rapid_db)

    trust_db = str(tmp_path / "trust.db")
    repo = VouchRepository(trust_db)
    repo.add_genesis_node(HIGH_TRUST)
    repo.create_vouch(HIGH_TRUST, MID_TRUST, "met_in_person")

    trust = WebOfTrustService(VouchRepository(trust_db))
    assert trust.compute_trust_score(HIGH_TRUST).computed_trust >= 0.7
    assert 0.5 <= trust.compute_trust_score(MID_TRUST).computed_trust < 1.0
    assert trust.compute_trust_score(NO_CHAIN).computed_trust < 0.3

    app.dependency_overrides[get_rapid_response_service] = (
        lambda: RapidResponseService(db_path=rapid_db)
    )
    app.dependency_overrides[get_trust_service] = (
        lambda: WebOfTrustService(VouchRepository(trust_db))
    )
    try:
        yield TestClient(app), tokens, rapid_db
    finally:
        app.dependency_overrides.clear()


def test_trigger_without_token_is_401(rapid_client):
    client, _, _ = rapid_client
    resp = client.post(
        "/api/rapid-response/alerts/trigger",
        json=_trigger_body(),
        headers=_csrf(client),
    )
    assert resp.status_code == 401, f"expected 401, got {resp.status_code}: {resp.text}"


def test_trigger_with_valid_token_creates_alert(rapid_client):
    """High-trust user (trust 1.0) triggers a WATCH alert -> 200 and the
    alert really exists in the rapid response database, reported by the
    caller (never a caller-chosen user_id)."""
    client, tokens, rapid_db = rapid_client
    headers = {**_csrf(client), "Authorization": f"Bearer {tokens[HIGH_TRUST]}"}

    resp = client.post(
        "/api/rapid-response/alerts/trigger",
        json=_trigger_body("watch"),
        headers=headers,
    )
    assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.text}"
    body = resp.json()
    assert body["success"] is True
    alert_id = body["alert_id"]
    assert alert_id
    assert body["alert_level"] == "watch"

    repo = RapidResponseRepository(rapid_db)
    alert = repo.get_alert(alert_id)
    assert alert is not None, "trigger reported success but alert is not in the database"
    assert alert.reported_by == HIGH_TRUST, (
        f"alert reported by {alert.reported_by!r}, expected the caller {HIGH_TRUST!r}"
    )
    assert alert.cell_id == CELL_ID
    assert alert.status.value == "active"
    assert alert.bundle_id, "alert must be propagated via a DTN bundle"


def test_trigger_low_trust_user_gets_403_not_500(rapid_client):
    """User with no vouch chain (trust 0.0 < 0.3) triggering WATCH -> 403,
    never 500."""
    client, tokens, rapid_db = rapid_client
    headers = {**_csrf(client), "Authorization": f"Bearer {tokens[NO_CHAIN]}"}

    resp = client.post(
        "/api/rapid-response/alerts/trigger",
        json=_trigger_body("watch"),
        headers=headers,
    )
    assert resp.status_code == 403, f"expected 403, got {resp.status_code}: {resp.text}"
    assert RapidResponseRepository(rapid_db).get_alerts_by_status is not None
    assert len(RapidResponseRepository(rapid_db).get_active_alerts(CELL_ID)) == 0


def test_trigger_critical_by_mid_trust_user(rapid_client):
    """Mid-trust user (trust ~0.8 >= 0.7) can trigger CRITICAL -> 200, and
    the no-chain user gets 403 for CRITICAL (never 500)."""
    client, tokens, rapid_db = rapid_client
    headers = {**_csrf(client), "Authorization": f"Bearer {tokens[MID_TRUST]}"}

    resp = client.post(
        "/api/rapid-response/alerts/trigger",
        json=_trigger_body("critical"),
        headers=headers,
    )
    assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.text}"

    low_headers = {**_csrf(client), "Authorization": f"Bearer {tokens[NO_CHAIN]}"}
    resp = client.post(
        "/api/rapid-response/alerts/trigger",
        json=_trigger_body("critical"),
        headers=low_headers,
    )
    assert resp.status_code == 403, f"expected 403, got {resp.status_code}: {resp.text}"
