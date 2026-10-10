"""GAP-165: Discovery Search Distance Filter Not Implemented.

Acceptance (driven through the public FastAPI interface with a temp DB):
seed a viewer user and two listings with Location lat/lon (creator X at
~10km from the viewer, creator Y at ~200km), both passing the
trust/visibility filters. GET /discovery/resources?user_id=<viewer>&
max_distance_km=50 must return listing X (with distance_km ~10 populated)
and must NOT return listing Y.

Fails today: distance_km is never assigned on DiscoveryResult (always
None) and the max_distance_km filter never ran from this endpoint.
"""
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import valueflows_node.app.database as vf_database
from app.database.vouch_repository import VouchRepository

# ~111.19 km per degree of latitude:
# X is 0.09 deg away (~10.0 km), Y is 1.8 deg away (~200 km).
LOC_VIEWER = (40.0, -100.0)
LOC_X = (40.09, -100.0)
LOC_Y = (41.8, -100.0)


def _seed(db_path: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    for uid, name in (
        ("agent:v", "V"), ("agent:x", "X"), ("agent:y", "Y"),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO users (id, name, email, public_key, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (uid, name, f"{name.lower()}@mesh.local", f"test-pk-{name.lower()}", now),
        )

    for loc_id, name, (lat, lon) in (
        ("loc:v", "Viewer place", LOC_VIEWER),
        ("loc:x", "X place", LOC_X),
        ("loc:y", "Y place", LOC_Y),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO locations"
            " (id, name, latitude, longitude, created_at) VALUES (?, ?, ?, ?, ?)",
            (loc_id, name, lat, lon, now),
        )

    for aid, name, primary_loc in (
        ("agent:v", "V", "loc:v"),
        ("agent:x", "X", None),
        ("agent:y", "Y", None),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO agents"
            " (id, name, agent_type, primary_location_id, status, created_at)"
            " VALUES (?, ?, 'person', ?, 'active', ?)",
            (aid, name, primary_loc, now),
        )

    cur.execute(
        "INSERT OR REPLACE INTO resource_specs (id, name, category, created_at)"
        " VALUES (?, ?, 'food', ?)",
        ("spec:1", "Garden vegetables", now),
    )

    for lid, agent_id, loc_id in (
        ("listing:x", "agent:x", "loc:x"),
        ("listing:y", "agent:y", "loc:y"),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO listings"
            " (id, listing_type, resource_spec_id, agent_id, anonymous,"
            "  location_id, visibility, status, created_at)"
            " VALUES (?, 'offer', 'spec:1', ?, 0, ?, 'network_wide', 'active', ?)",
            (lid, agent_id, loc_id, now),
        )

    conn.commit()
    conn.close()

    # X and Y each vouch for the viewer: both listings pass the
    # network_wide (>= 0.1) and min_trust (0.3) filters.
    vouch_repo = VouchRepository(db_path)
    vouch_repo.create_vouch("agent:x", "agent:v", "met_in_person")
    vouch_repo.create_vouch("agent:y", "agent:v", "met_in_person")


@pytest.fixture()
def client(tmp_path):
    db_path = str(tmp_path / "vf_gap165.db")
    old_instance = vf_database._db_instance
    vf_database._db_instance = None
    vf_database.initialize_database(db_path)
    _seed(db_path)
    try:
        from valueflows_node.app.main import app
        with TestClient(app) as test_client:
            yield test_client
    finally:
        # Do not close the VFDatabase here: request handlers (TestClient
        # portal thread) replace its connection with one owned by that
        # thread, and sqlite connections are thread-bound.
        vf_database._db_instance = old_instance


def _results_by_listing_id(client: TestClient, params: dict) -> dict:
    response = client.get("/discovery/resources", params=params)
    assert response.status_code == 200, response.text
    return {entry["listing"]["id"]: entry for entry in response.json()}


def test_near_listing_returned_with_populated_distance_km(client):
    """max_distance_km=50 returns the ~10km listing with distance_km ~10."""
    by_id = _results_by_listing_id(
        client, {"user_id": "agent:v", "max_distance_km": 50}
    )
    assert "listing:x" in by_id
    distance_km = by_id["listing:x"]["distance_km"]
    assert distance_km is not None
    # Reported as a coarse band (privacy: no trilateration), rounded up from ~10 km
    assert distance_km in (10.0, 25.0)


def test_distance_is_banded_not_exact(client):
    """Exact distances would let a viewer trilaterate where someone lives."""
    from valueflows_node.app.api.vf.discovery import DISTANCE_BANDS_KM
    by_id = _results_by_listing_id(client, {"user_id": "agent:v", "max_distance_km": 5000})
    for result in by_id.values():
        d = result["distance_km"]
        if d is not None:
            assert d in DISTANCE_BANDS_KM or d % 1000 == 0, f"distance {d} is not a coarse band"


def test_far_listing_excluded_by_max_distance_km(client):
    """The ~200km listing is excluded at max_distance_km=50 but included
    at a range that reaches it (proof the filter measures real distance)."""
    by_id = _results_by_listing_id(
        client, {"user_id": "agent:v", "max_distance_km": 50}
    )
    assert "listing:y" not in by_id

    wider = _results_by_listing_id(
        client, {"user_id": "agent:v", "max_distance_km": 250}
    )
    assert "listing:y" in wider
    assert wider["listing:y"]["distance_km"] == 250.0  # ~200 km, reported as its band
