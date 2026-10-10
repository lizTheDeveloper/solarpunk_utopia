"""GAP-124: Inter-Community Discovery Missing User Context.

Acceptance (driven through the public FastAPI interface with a temp DB):
- Users A and B are members of community C1 via community_memberships;
  user C is a member of community C2.
- B has sharing preference visibility=my_community and an active listing
  with community_id=C1 and a location within 10km of A's location.
  GET /discovery/resources?user_id=A returns B's listing with
  is_cross_community=False.
- A second listing by B with visibility=network_wide is returned to C
  (different community, trust >= 0.1) with is_cross_community=True.
- A listing whose location is ~100km away from the viewer is excluded
  when max_distance_km=50 (and included when the range allows it).
"""
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import valueflows_node.app.database as vf_database
from valueflows_node.app.models.sharing_preference import (
    SharingPreferenceCreate,
    VisibilityLevel,
)
from valueflows_node.app.repositories.sharing_preference_repo import (
    SharingPreferenceRepository,
)
from app.database.vouch_repository import VouchRepository

# Coordinates: ~111.19 km per degree of latitude.
# A is at (40.0, -100.0); B's listings are 0.045 deg away (~5.0 km);
# the far listing is 0.9 deg away (~100 km).
LOC_A = (40.0, -100.0)
LOC_B = (40.045, -100.0)
LOC_FAR = (40.9, -100.0)


def _seed(db_path: str) -> None:
    """Create users, communities, memberships, agents, locations, listings,
    vouches, and sharing preferences in the temp database."""
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    for uid, name in (
        ("agent:a", "A"), ("agent:b", "B"), ("agent:c", "C"), ("agent:g", "G"),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO users (id, name, email, public_key, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (uid, name, f"{name.lower()}@mesh.local", f"test-pk-{name.lower()}", now),
        )

    for cid, cname in (
        ("community:c1", "Community One"), ("community:c2", "Community Two"),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO communities"
            " (id, name, description, created_at, settings, is_public)"
            " VALUES (?, ?, ?, ?, ?, 1)",
            (cid, cname, "test community", now, "{}"),
        )

    for mid, uid, cid in (
        ("membership:a-c1", "agent:a", "community:c1"),
        ("membership:b-c1", "agent:b", "community:c1"),
        ("membership:c-c2", "agent:c", "community:c2"),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO community_memberships"
            " (id, user_id, community_id, role, joined_at) VALUES (?, ?, ?, 'member', ?)",
            (mid, uid, cid, now),
        )

    for loc_id, name, (lat, lon) in (
        ("loc:a", "A's place", LOC_A),
        ("loc:b", "B's place", LOC_B),
        ("loc:far", "Far place", LOC_FAR),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO locations"
            " (id, name, latitude, longitude, created_at) VALUES (?, ?, ?, ?, ?)",
            (loc_id, name, lat, lon, now),
        )

    for aid, name, primary_loc in (
        ("agent:a", "A", "loc:a"),
        ("agent:b", "B", None),
        ("agent:c", "C", None),
        ("agent:g", "G", None),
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

    # (id, community_id, location_id, visibility override)
    for lid, cid, loc_id, visibility in (
        ("listing:b-community", "community:c1", "loc:b", None),
        ("listing:b-network", "community:c1", "loc:b", "network_wide"),
        ("listing:b-far", "community:c1", "loc:far", None),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO listings"
            " (id, listing_type, resource_spec_id, agent_id, anonymous,"
            "  location_id, community_id, visibility, status, created_at)"
            " VALUES (?, 'offer', 'spec:1', 'agent:b', 0, ?, ?, ?, 'active', ?)",
            (lid, loc_id, cid, visibility, now),
        )

    conn.commit()
    conn.close()

    # Web of trust: G is a genesis node vouching for A, B, and C;
    # A knows B (same community); B knows C.
    vouch_repo = VouchRepository(db_path)
    vouch_repo.add_genesis_node("agent:g")
    for voucher, vouchee in (
        ("agent:g", "agent:a"),
        ("agent:g", "agent:b"),
        ("agent:g", "agent:c"),
        ("agent:a", "agent:b"),
        ("agent:b", "agent:c"),
    ):
        vouch_repo.create_vouch(voucher, vouchee, "met_in_person")

    prefs = SharingPreferenceRepository(db_path)
    prefs.set_preference(
        "agent:b",
        SharingPreferenceCreate(visibility=VisibilityLevel.MY_COMMUNITY),
    )


@pytest.fixture()
def client(tmp_path):
    db_path = str(tmp_path / "vf_gap124.db")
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
        # thread, and sqlite connections are thread-bound. The temp file
        # is removed with tmp_path and the instance is released to GC.
        vf_database._db_instance = old_instance


def _results_by_listing_id(client: TestClient, params: dict) -> dict:
    response = client.get("/discovery/resources", params=params)
    assert response.status_code == 200, response.text
    return {entry["listing"]["id"]: entry for entry in response.json()}


def test_same_community_listing_visible_to_member(client):
    """A (in C1) sees B's my_community listing from C1, not cross-community."""
    by_id = _results_by_listing_id(client, {"user_id": "agent:a"})
    assert "listing:b-community" in by_id
    assert by_id["listing:b-community"]["is_cross_community"] is False


def test_cross_community_network_wide_listing_badged(client):
    """C (in C2) sees B's network_wide listing from C1 as cross-community,
    and does NOT see B's my_community listing."""
    by_id = _results_by_listing_id(client, {"user_id": "agent:c"})
    assert "listing:b-network" in by_id
    assert by_id["listing:b-network"]["is_cross_community"] is True
    assert "listing:b-community" not in by_id
    assert "listing:b-far" not in by_id


def test_far_listing_excluded_by_max_distance(client):
    """A listing ~100km away is excluded at max_distance_km=50 and included
    when the range allows it (proof the filter measures real distance)."""
    by_id = _results_by_listing_id(
        client, {"user_id": "agent:a", "max_distance_km": 50}
    )
    assert "listing:b-far" not in by_id
    assert "listing:b-community" in by_id

    wider = _results_by_listing_id(
        client, {"user_id": "agent:a", "max_distance_km": 150}
    )
    assert "listing:b-far" in wider
