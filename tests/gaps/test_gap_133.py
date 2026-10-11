"""GAP-133: VisibilitySelector Not Connected to Backend.

The create/edit pages send a per-listing ``visibility`` (and
``community_id``), but the value was silently dropped end-to-end:
ListingCreate had no such field, the repository INSERT omitted the column,
ListingUpdate had no such field, and discovery therefore never had a
per-listing value to override the user-level sharing preference with.

Acceptance (public FastAPI interface + the service's public method,
temp database):
(a) POST /vf/listings with {listing_type: 'offer', agent_id: 'agent:alice',
    resource_spec_id: 'spec:1', visibility: 'my_cell'} returns 201,
    GET /vf/listings/{id} shows visibility == 'my_cell', and
    SELECT visibility FROM listings WHERE id = ? returns 'my_cell'.
(b) Creator 'agent:alice' has a user-level SharingPreference of
    visibility='network_wide' and a listing stored with visibility='my_cell'.
    InterCommunityService.can_see_resource, driven by the stored
    per-listing value, returns True for a viewer in the same cell as the
    creator and False for a viewer in a different cell - the per-listing
    override wins over the user-level preference.
(c) PATCH /vf/listings/{id} (owner, authenticated) can change visibility.
"""
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import valueflows_node.app.database as vf_database
from valueflows_node.app.database.vouch_repository import VouchRepository
from valueflows_node.app.models.sharing_preference import (
    SharingPreferenceCreate,
    VisibilityLevel,
)
from valueflows_node.app.repositories.sharing_preference_repo import (
    SharingPreferenceRepository,
)
from valueflows_node.app.services.inter_community_service import (
    InterCommunityService,
)
from tests.gaps.helpers import seed_app_db

CREATOR = "agent:alice"
SAME_CELL_VIEWER = "agent:cellmate"
DIFFERENT_CELL_VIEWER = "agent:outsider"


def _seed(db_path: str) -> None:
    """Agents, a resource spec, a user-level network_wide preference for the
    creator, and a one-hop vouch path so the outsider has a trust
    connection (the outsider *would* see a network_wide resource)."""
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    for aid, name in (
        (CREATOR, "Alice"),
        (SAME_CELL_VIEWER, "Cellmate"),
        (DIFFERENT_CELL_VIEWER, "Outsider"),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO agents"
            " (id, name, agent_type, status, created_at)"
            " VALUES (?, ?, 'person', 'active', ?)",
            (aid, name, now),
        )

    cur.execute(
        "INSERT OR REPLACE INTO resource_specs (id, name, category, created_at)"
        " VALUES (?, ?, 'food', ?)",
        ("spec:1", "Garden vegetables", now),
    )
    conn.commit()
    conn.close()

    prefs = SharingPreferenceRepository(db_path)
    prefs.set_preference(
        CREATOR,
        SharingPreferenceCreate(visibility=VisibilityLevel.NETWORK_WIDE),
    )

    vouch_repo = VouchRepository(db_path)
    vouch_repo.create_vouch(DIFFERENT_CELL_VIEWER, CREATOR, "met_in_person")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """VF app against a temp database, plus a temp app DB holding a session
    token for the creator (for the authenticated PATCH check)."""
    db_path = str(tmp_path / "vf_gap133.db")
    old_instance = vf_database._db_instance
    vf_database._db_instance = None
    vf_database.initialize_database(db_path)
    _seed(db_path)

    auth_db = str(tmp_path / "app_gap133.db")
    tokens = seed_app_db(auth_db, members=(CREATOR,))
    monkeypatch.setenv("DB_PATH", auth_db)

    try:
        from valueflows_node.app.main import app

        with TestClient(app) as test_client:
            yield test_client, db_path, tokens
    finally:
        vf_database._db_instance = old_instance


def _stored_visibility(db_path: str, listing_id: str):
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT visibility FROM listings WHERE id = ?", (listing_id,)
        ).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def test_create_listing_accepts_and_persists_visibility(client):
    """(a) POST with visibility='my_cell' -> 201, echoed by GET, stored in SQL."""
    test_client, db_path, _ = client

    response = test_client.post(
        "/vf/listings",
        json={
            "listing_type": "offer",
            "agent_id": CREATOR,
            "resource_spec_id": "spec:1",
            "visibility": "my_cell",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["visibility"] == "my_cell"
    listing_id = body["id"]

    got = test_client.get(f"/vf/listings/{listing_id}")
    assert got.status_code == 200, got.text
    assert got.json()["visibility"] == "my_cell"

    assert _stored_visibility(db_path, listing_id) == "my_cell"


async def test_per_listing_override_wins_over_user_preference(client):
    """(b) User-level preference is network_wide, the stored listing is
    my_cell: same-cell viewer sees it, different-cell viewer does not, and
    the different-cell viewer *would* see it without the override (proof
    the per-listing value is what hides it)."""
    test_client, db_path, _ = client

    response = test_client.post(
        "/vf/listings",
        json={
            "listing_type": "offer",
            "agent_id": CREATOR,
            "resource_spec_id": "spec:1",
            "visibility": "my_cell",
        },
    )
    assert response.status_code == 201, response.text
    listing_id = response.json()["id"]

    stored_visibility = _stored_visibility(db_path, listing_id)
    assert stored_visibility == "my_cell"

    service = InterCommunityService(
        SharingPreferenceRepository(db_path),
        VouchRepository(db_path),
    )

    same_cell = await service.can_see_resource(
        viewer_id=SAME_CELL_VIEWER,
        creator_id=CREATOR,
        viewer_cell_id="cell-a",
        creator_cell_id="cell-a",
        visibility_override=stored_visibility,
    )
    assert same_cell is True, (
        "same-cell viewer must see a my_cell listing"
    )

    different_cell = await service.can_see_resource(
        viewer_id=DIFFERENT_CELL_VIEWER,
        creator_id=CREATOR,
        viewer_cell_id="cell-b",
        creator_cell_id="cell-a",
        visibility_override=stored_visibility,
    )
    assert different_cell is False, (
        "per-listing my_cell must hide the listing from other cells"
    )

    without_override = await service.can_see_resource(
        viewer_id=DIFFERENT_CELL_VIEWER,
        creator_id=CREATOR,
        viewer_cell_id="cell-b",
        creator_cell_id="cell-a",
    )
    assert without_override is True, (
        "control: the outsider has a trust path, so the user-level "
        "network_wide preference alone would make the listing visible"
    )


def test_owner_can_change_visibility_via_patch(client):
    """(c) The edit flow can actually change a stored visibility."""
    test_client, db_path, tokens = client

    response = test_client.post(
        "/vf/listings",
        json={
            "listing_type": "offer",
            "agent_id": CREATOR,
            "resource_spec_id": "spec:1",
            "visibility": "my_cell",
        },
    )
    assert response.status_code == 201, response.text
    listing_id = response.json()["id"]

    updated = test_client.patch(
        f"/vf/listings/{listing_id}",
        json={"visibility": "network_wide"},
        headers={"Authorization": f"Bearer {tokens[CREATOR]}"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["visibility"] == "network_wide"

    got = test_client.get(f"/vf/listings/{listing_id}")
    assert got.status_code == 200, got.text
    assert got.json()["visibility"] == "network_wide"
    assert _stored_visibility(db_path, listing_id) == "network_wide"
