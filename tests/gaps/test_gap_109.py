"""GAP-109 acceptance test: sanctuary resource verification requires a real
steward (trust >= 0.9), and two DISTINCT stewards take a resource to VERIFIED.

Root cause under test:
- app/api/sanctuary.py verify_sanctuary_resource authenticated the caller
  (require_user_id) but performed NO steward check. Any logged-in account —
  including one with computed trust 0.0 (no vouch chain, i.e. a total
  stranger or infiltrator) — could POST /api/sanctuary/resources/{id}/verify
  and record a verification of a safe house people at risk would be sent to.
  A single compromised account plus any second account could flip a hostile
  location to VERIFIED.

Acceptance (traced against the running app):
- POST /api/sanctuary/resources/{id}/verify without a session -> 401
- POST with a session but trust < 0.9 -> 403
- two distinct stewards (trust >= 0.9) -> 200 each, and the resource ends
  VERIFIED (visible in the verification status and the available list)
- the same steward verifying twice is rejected
"""

from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.api.sanctuary import get_sanctuary_service
from app.auth.middleware import get_vouch_repo
from app.database.vouch_repository import VouchRepository
from app.services.sanctuary_service import SanctuaryService
from app.services.web_of_trust_service import WebOfTrustService
from tests.conftest import init_test_db
from tests.gaps.helpers import seed_app_db

STEWARDS = ("steward-a", "steward-b")  # genesis nodes -> computed trust 1.0
LOW_TRUST = "low-trust"                # no vouch chain -> computed trust 0.0

CELL = "cell-verify"


@pytest.fixture()
def real_app_client(tmp_path, monkeypatch):
    """Real app (app.main.app) with real session-token auth and real trust
    computation in temp databases: two genesis stewards (trust 1.0) and one
    user with no vouch chain (trust 0.0)."""
    auth_db = str(tmp_path / "app.db")
    tokens = seed_app_db(auth_db, members=(*STEWARDS, LOW_TRUST), cell_id=CELL)
    monkeypatch.setenv("DB_PATH", auth_db)

    trust_db = str(tmp_path / "trust.db")
    seed_repo = VouchRepository(trust_db)
    for steward in STEWARDS:
        seed_repo.add_genesis_node(steward)
    # LOW_TRUST deliberately gets no vouch chain -> trust 0.0

    trust = WebOfTrustService(VouchRepository(trust_db))
    for steward in STEWARDS:
        assert trust.compute_trust_score(steward).computed_trust >= 0.9
    assert trust.compute_trust_score(LOW_TRUST).computed_trust < 0.9

    sanct_db = str(tmp_path / "sanctuary.db")
    init_test_db(sanct_db)

    app.dependency_overrides[get_vouch_repo] = lambda: VouchRepository(trust_db)
    app.dependency_overrides[get_sanctuary_service] = (
        lambda: SanctuaryService(db_path=sanct_db)
    )
    try:
        client = TestClient(app)
        yield client, tokens, _csrf(client)
    finally:
        app.dependency_overrides.clear()


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200, resp.text
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


VERIFY_BODY = {
    "verification_method": "in_person",
    "notes": "back door exit checked, quiet street",
    "escape_routes_verified": True,
    "capacity_verified": True,
    "buddy_protocol_available": True,
}


def _offer_resource(client: TestClient, csrf: dict, token: str) -> str:
    resp = client.post(
        "/api/sanctuary/resources/offer",
        json={
            "resource_type": "safe_space",
            "cell_id": CELL,
            "description": "cabin in the pines",
            "capacity": 2,
            "duration_days": 7,
        },
        headers={**csrf, **_auth(token)},
    )
    assert resp.status_code == 200, f"offer failed: {resp.status_code} {resp.text}"
    return resp.json()["resource_id"]


def _verify(client: TestClient, csrf: dict, resource_id: str, token: str) -> TestClient:
    return client.post(
        f"/api/sanctuary/resources/{resource_id}/verify",
        json=VERIFY_BODY,
        headers={**csrf, **_auth(token)},
    )


def _verify_anonymous(client: TestClient, csrf: dict, resource_id: str):
    return client.post(
        f"/api/sanctuary/resources/{resource_id}/verify",
        json=VERIFY_BODY,
        headers=csrf,
    )


def test_unauthenticated_verify_is_rejected_401(real_app_client):
    """POST verify without a session token -> 401, no verification recorded."""
    client, tokens, csrf = real_app_client
    resource_id = _offer_resource(client, csrf, tokens[STEWARDS[0]])

    resp = _verify_anonymous(client, csrf, resource_id)
    assert resp.status_code == 401, f"expected 401, got {resp.status_code}: {resp.text}"

    status = client.get(
        f"/api/sanctuary/resources/{resource_id}/verification-status",
        headers=_auth(tokens[STEWARDS[0]]),
    )
    # No verification may have been recorded by the anonymous caller
    assert status.status_code == 200, status.text
    assert status.json()["verification_count"] == 0, f"anonymous verification was recorded: {status.text}"
    assert status.json()["verified_by"] == []


def test_low_trust_user_cannot_verify_403(real_app_client):
    """Authenticated user with trust 0.0 (< 0.9) -> 403, no verification recorded."""
    client, tokens, csrf = real_app_client
    resource_id = _offer_resource(client, csrf, tokens[STEWARDS[0]])

    resp = _verify(client, csrf, resource_id, tokens[LOW_TRUST])
    assert resp.status_code == 403, f"expected 403, got {resp.status_code}: {resp.text}"

    status = client.get(
        f"/api/sanctuary/resources/{resource_id}/verification-status",
        headers=_auth(tokens[STEWARDS[0]]),
    )
    assert status.status_code == 200, status.text
    assert status.json()["verification_count"] == 0, f"low-trust verification was recorded: {status.text}"
    assert status.json()["verified_by"] == []


def test_two_distinct_stewards_take_resource_to_verified(real_app_client):
    """steward-a (trust 1.0) -> 200 pending, steward-b (trust 1.0) -> 200 and
    the resource is VERIFIED: status endpoint agrees, and the resource shows
    up in the high-trust available list."""
    client, tokens, csrf = real_app_client
    resource_id = _offer_resource(client, csrf, tokens[STEWARDS[0]])

    first = _verify(client, csrf, resource_id, tokens[STEWARDS[0]])
    assert first.status_code == 200, f"first verification failed: {first.status_code} {first.text}"
    body1 = first.json()
    assert body1["success"] is True
    assert body1["verification_count"] == 1
    assert body1["status"] == "pending"
    assert body1["needs_second_verification"] is True

    second = _verify(client, csrf, resource_id, tokens[STEWARDS[1]])
    assert second.status_code == 200, f"second verification failed: {second.status_code} {second.text}"
    body2 = second.json()
    assert body2["success"] is True
    assert body2["verification_count"] == 2
    assert body2["status"] == "verified"
    assert body2["needs_second_verification"] is False

    status = client.get(
        f"/api/sanctuary/resources/{resource_id}/verification-status",
        headers=_auth(tokens[STEWARDS[0]]),
    )
    assert status.status_code == 200, status.text
    s = status.json()
    assert s["verification_count"] == 2
    assert s["is_valid"] is True
    assert sorted(s["verified_by"]) == sorted(STEWARDS)

    # A high-trust caller now sees the verified resource in the cell listing
    listing = client.get(
        f"/api/sanctuary/resources/available/{CELL}",
        headers=_auth(tokens[STEWARDS[0]]),
    )
    assert listing.status_code == 200, listing.text
    listed = listing.json()["resources"]
    assert [r["id"] for r in listed] == [resource_id]
    assert listed[0]["verification_status"] == "verified"


def test_same_steward_cannot_verify_twice(real_app_client):
    """One account must not count twice: steward-a verifies, then tries again
    -> rejected, and the resource is still pending (not VERIFIED)."""
    client, tokens, csrf = real_app_client
    resource_id = _offer_resource(client, csrf, tokens[STEWARDS[0]])

    first = _verify(client, csrf, resource_id, tokens[STEWARDS[0]])
    assert first.status_code == 200, first.text

    repeat = _verify(client, csrf, resource_id, tokens[STEWARDS[0]])
    assert repeat.status_code == 400, f"repeat verification not rejected: {repeat.status_code} {repeat.text}"

    status = client.get(
        f"/api/sanctuary/resources/{resource_id}/verification-status",
        headers=_auth(tokens[STEWARDS[0]]),
    )
    assert status.status_code == 200, status.text
    assert status.json()["verification_count"] == 1
    assert status.json()["needs_second_verification"] is True
