"""GAP-143 acceptance test: GPS coordinates supplied by the client must
actually be stored on the alert and exposed to responders.

Acceptance (from triage):
- as an authenticated user with trust >= 0.7, POST
  /api/rapid-response/alerts/trigger with include_coordinates=true and
  coordinates={'lat': 37.77, 'lon': -122.42}
- the created alert's coordinates must equal the sent value, not None
- GET /alerts/{alert_id} must expose the coordinates so responders can see them

Fails today: TriggerAlertRequest has no coordinates field and the route
hardcodes coordinates to None, so alerts are always stored with coordinates
NULL even when the user opts in.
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

REPORTER = "u1"  # genesis node -> trust 1.0 (>= 0.7 required for CRITICAL)

CELL_ID = "cell-1"
SENT_COORDS = {"lat": 37.77, "lon": -122.42}


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


def _trigger_body(**overrides) -> dict:
    body = {
        "alert_type": "ice_raid",
        "alert_level": "critical",
        "cell_id": CELL_ID,
        "location_hint": "7th & Main, downtown",
        "description": "Situational awareness alert (test)",
        "include_coordinates": False,
    }
    body.update(overrides)
    return body


@pytest.fixture()
def rapid_client(tmp_path, monkeypatch):
    auth_db = str(tmp_path / "app.db")
    tokens = seed_app_db(auth_db, members=(REPORTER,))
    monkeypatch.setenv("DB_PATH", auth_db)

    rapid_db = str(tmp_path / "rapid.db")
    init_test_db(rapid_db)

    trust_db = str(tmp_path / "trust.db")
    repo = VouchRepository(trust_db)
    repo.add_genesis_node(REPORTER)
    trust = WebOfTrustService(VouchRepository(trust_db))
    assert trust.compute_trust_score(REPORTER).computed_trust >= 0.7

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


def _trigger(client, tokens, body):
    headers = {**_csrf(client), "Authorization": f"Bearer {tokens[REPORTER]}"}
    return client.post("/api/rapid-response/alerts/trigger", json=body, headers=headers)


def test_coordinates_are_stored_on_the_alert(rapid_client):
    client, tokens, rapid_db = rapid_client

    resp = _trigger(client, tokens, _trigger_body(
        include_coordinates=True,
        coordinates=SENT_COORDS,
    ))
    assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.text}"
    alert_id = resp.json()["alert_id"]

    service = RapidResponseService(rapid_db)
    alert = service.get_alert(alert_id)
    assert alert is not None
    assert alert.coordinates == SENT_COORDS, (
        f"expected stored coordinates {SENT_COORDS}, got {alert.coordinates!r}"
    )


def test_coordinates_are_exposed_to_responders(rapid_client):
    """GET /alerts/{alert_id} must include the coordinates so people
    coordinating the response can actually see where the alert was."""
    client, tokens, _ = rapid_client

    resp = _trigger(client, tokens, _trigger_body(
        include_coordinates=True,
        coordinates=SENT_COORDS,
    ))
    assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.text}"
    alert_id = resp.json()["alert_id"]

    headers = {"Authorization": f"Bearer {tokens[REPORTER]}"}
    detail = client.get(f"/api/rapid-response/alerts/{alert_id}", headers=headers)
    assert detail.status_code == 200, f"expected 200, got {detail.status_code}: {detail.text}"
    assert detail.json()["alert"]["coordinates"] == SENT_COORDS


def test_opt_in_without_gps_fix_is_honest_none(rapid_client):
    """include_coordinates=true but the device could not get a fix: the alert
    is still created, with coordinates honestly null (never a fake value)."""
    client, tokens, rapid_db = rapid_client

    resp = _trigger(client, tokens, _trigger_body(include_coordinates=True))
    assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.text}"
    alert = RapidResponseService(rapid_db).get_alert(resp.json()["alert_id"])
    assert alert.coordinates is None


def test_coordinates_ignored_when_not_opted_in(rapid_client):
    """OPSEC: the flag gates the data. coordinates in the body with
    include_coordinates=false must not be stored."""
    client, tokens, rapid_db = rapid_client

    resp = _trigger(client, tokens, _trigger_body(
        include_coordinates=False,
        coordinates=SENT_COORDS,
    ))
    assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.text}"
    alert = RapidResponseService(rapid_db).get_alert(resp.json()["alert_id"])
    assert alert.coordinates is None, "coordinates must be dropped unless the caller opts in"


def test_malformed_coordinates_rejected(rapid_client):
    client, tokens, rapid_db = rapid_client

    resp = _trigger(client, tokens, _trigger_body(
        include_coordinates=True,
        coordinates={"lat": 999.0, "lon": -122.42},
    ))
    assert resp.status_code == 422, f"expected 422, got {resp.status_code}: {resp.text}"
    assert len(RapidResponseRepository(rapid_db).get_active_alerts(CELL_ID)) == 0

    resp = _trigger(client, tokens, _trigger_body(
        include_coordinates=True,
        coordinates={"lat": "not-a-number"},
    ))
    assert resp.status_code == 422, f"expected 422, got {resp.status_code}: {resp.text}"
