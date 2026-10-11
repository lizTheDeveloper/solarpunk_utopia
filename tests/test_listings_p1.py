"""Phase 1 listings: offers and needs actually load and display.

Acceptance (driven through the public FastAPI interface with a temp DB):
- GET /vf/listings returns each listing's title and the poster's display
  name (agent_name), resolved from the users table — cards need a name,
  never a raw id, and never "Unknown".
- Anonymous listings never reveal their poster: agent_name and agent_id
  are both null, and creating an anonymous listing with an agent_id
  drops the agent_id.
- The community_id filter returns that community's listings plus
  community-less (network-wide) listings, and nothing from other
  communities.
"""
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import valueflows_node.app.database as vf_database


def _seed(db_path: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    for uid, name in (("agent:ann", "Ann"), ("agent:maria", "Maria")):
        cur.execute(
            "INSERT OR REPLACE INTO users (id, name, email, public_key, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (uid, name, f"{name.lower()}@mesh.local", f"test-pk-{name.lower()}", now),
        )

    for cid, cname in (
        ("community:c1", "Oak Street Collective"),
        ("community:c2", "River Side Collective"),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO communities"
            " (id, name, description, created_at, settings, is_public)"
            " VALUES (?, ?, ?, ?, ?, 1)",
            (cid, cname, "test community", now, "{}"),
        )

    cur.execute(
        "INSERT OR REPLACE INTO resource_specs (id, name, category, created_at)"
        " VALUES (?, ?, 'food', ?)",
        ("spec:1", "Vegetables", now),
    )

    # (id, type, agent, anonymous, community, title)
    for lid, ltype, agent, anon, cid, title in (
        ("listing:ann-c1", "offer", "agent:ann", 0, "community:c1", "Garden tomatoes"),
        ("listing:ann-c2", "offer", "agent:ann", 0, "community:c2", "Riverside tomatoes"),
        ("listing:ann-none", "offer", "agent:ann", 0, None, "Network-wide jam"),
        ("listing:maria-need", "need", "agent:maria", 0, "community:c1", "Need tomatoes"),
        ("listing:anon-gift", "offer", None, 1, "community:c1", "Mystery bread"),
    ):
        cur.execute(
            "INSERT OR REPLACE INTO listings"
            " (id, listing_type, resource_spec_id, agent_id, anonymous,"
            "  community_id, title, status, created_at)"
            " VALUES (?, ?, 'spec:1', ?, ?, ?, ?, 'active', ?)",
            (lid, ltype, agent, anon, cid, title, now),
        )

    conn.commit()
    conn.close()


@pytest.fixture()
def client(tmp_path):
    db_path = str(tmp_path / "vf_p1_listings.db")
    old_instance = vf_database._db_instance
    vf_database._db_instance = None
    vf_database.initialize_database(db_path)
    _seed(db_path)
    try:
        from valueflows_node.app.main import app
        with TestClient(app) as test_client:
            yield test_client
    finally:
        # Do not close the VFDatabase here: TestClient portal threads own
        # their own connections and sqlite connections are thread-bound.
        vf_database._db_instance = old_instance


def _browse(client: TestClient, **params) -> dict:
    response = client.get("/vf/listings", params=params)
    assert response.status_code == 200, response.text
    return {entry["id"]: entry for entry in response.json()["listings"]}


def test_browse_returns_title_and_poster_display_name(client):
    """Cards read title and the poster's name — not ids, not 'Unknown'."""
    by_id = _browse(client, listing_type="offer")
    offer = by_id["listing:ann-c1"]
    assert offer["title"] == "Garden tomatoes"
    assert offer["agent_name"] == "Ann"
    assert offer["agent_name"] != "agent:ann"  # a name, never a raw id

    needs = _browse(client, listing_type="need")
    need = needs["listing:maria-need"]
    assert need["title"] == "Need tomatoes"
    assert need["agent_name"] == "Maria"


def test_anonymous_listing_never_reveals_the_poster(client):
    by_id = _browse(client, listing_type="offer")
    gift = by_id["listing:anon-gift"]
    assert gift["title"] == "Mystery bread"
    assert gift["anonymous"] is True
    assert gift["agent_name"] is None
    assert gift["agent_id"] is None


def test_anonymous_create_drops_the_agent_id(client):
    response = client.post(
        "/vf/listings",
        json={
            "listing_type": "offer",
            "resource_spec_id": "spec:1",
            "agent_id": "agent:ann",
            "anonymous": True,
            "quantity": 1,
            "unit": "loaves",
            "title": "Shelf bread",
        },
    )
    assert response.status_code == 200, response.text
    created = response.json()
    assert created["anonymous"] is True
    assert created["agent_id"] is None
    assert created["agent_name"] is None

    # It stays anonymous in the stored row, not just in the response
    detail = client.get(f"/vf/listings/{created['id']}")
    assert detail.status_code == 200
    assert detail.json()["agent_id"] is None
    assert detail.json()["agent_name"] is None


def test_community_filter_includes_community_less_listings(client):
    """Community browse = that community's listings + network-wide ones."""
    by_id = _browse(client, listing_type="offer", community_id="community:c1")
    assert "listing:ann-c1" in by_id      # in this community
    assert "listing:ann-none" in by_id    # community-less = network-wide
    assert "listing:ann-c2" not in by_id  # another community
    assert "listing:anon-gift" in by_id   # shelf gift in this community

    # Unfiltered browse still sees everything
    all_offers = _browse(client, listing_type="offer")
    assert set(all_offers) == {
        "listing:ann-c1", "listing:ann-c2", "listing:ann-none", "listing:anon-gift",
    }
