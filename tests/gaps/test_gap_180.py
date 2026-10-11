"""
GAP-180 acceptance test: governance voting runs on the mounted app router
and resolves eligible voters from the app's own (migrated) database.

Triage acceptance (verbatim):
  "In app.main.app, create cell with 2 members, POST /votes/create -> 200
   with exactly those 2 eligible_voters; db_path query param not accepted."

The gap's title-level claims ("router not mounted", "unmigrated commune.db")
describe the pre-GAP-142 code: at df1f646^ app/main.py had no governance
mount (POST /api/governance/votes/create -> 404) and
get_governance_service took ``db_path: str = "app/data/commune.db"`` as a
FastAPI dependency parameter (client-controllable ?db_path= against a file
the app never migrates). This test drives the real app.main.app end to end:
two users register through /auth/register, build a 2-member cell through
the cells API, and the created vote's eligible_voters must be exactly those
two real members.
"""

import pytest
import sqlite3
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.main import app

from tests.conftest import TEST_PASSWORD, register_user
from tests.gaps.helpers import seed_app_db


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


@pytest.fixture()
def client_with_db(tmp_path, monkeypatch):
    """Real app pointed at a fully-migrated throwaway database."""
    db_path = str(tmp_path / "app.db")
    # seed_app_db gives the auth service its users/sessions schema + every
    # migration (cells, cell_memberships, vote_sessions, ...).
    seed_app_db(db_path, cell_id="unused", members=())
    monkeypatch.setenv("DB_PATH", db_path)
    return TestClient(app), db_path


def test_create_vote_eligible_voters_are_exactly_the_two_cell_members(
    client_with_db,
):
    """Create a cell with 2 members through the real cells API, then
    POST /api/governance/votes/create must return 200 with exactly those
    two user ids as eligible_voters (read from cell_memberships in the
    app's own database)."""
    client, _ = client_with_db
    csrf = _csrf(client)

    # Two real users through the real auth API
    token_mara = register_user(client, "mara-180", TEST_PASSWORD)
    token_rey = register_user(client, "rey-180", TEST_PASSWORD)

    r = client.get("/auth/me", headers={"Authorization": f"Bearer {token_mara}"})
    assert r.status_code == 200, r.text
    id_mara = r.json()["id"]

    r = client.get("/auth/me", headers={"Authorization": f"Bearer {token_rey}"})
    assert r.status_code == 200, r.text
    id_rey = r.json()["id"]

    hm = {**csrf, "Authorization": f"Bearer {token_mara}"}
    hr = {**csrf, "Authorization": f"Bearer {token_rey}"}

    # Cell created by Mara (becomes steward), Rey invited and accepts
    r = client.post("/cells/", json={"name": "Harbor Cell 180"}, headers=hm)
    assert r.status_code == 200, r.text
    cell_id = r.json()["id"]

    r = client.post(
        f"/cells/{cell_id}/invite", json={"invitee_id": id_rey}, headers=hm
    )
    assert r.status_code == 200, r.text
    invitation_id = r.json()["invitation_id"]

    r = client.post(f"/cells/{cell_id}/invitations/{invitation_id}/accept", headers=hr)
    assert r.status_code == 200, r.text

    # The cell really has exactly these two active members
    r = client.get(f"/cells/{cell_id}/members", headers=hm)
    assert r.status_code == 200, r.text
    assert {m["user_id"] for m in r.json()} == {id_mara, id_rey}

    # The vote must be created against exactly those two members
    r = client.post(
        "/api/governance/votes/create",
        json={"proposal_id": "prop-180", "cell_id": cell_id},
        headers=hm,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body["eligible_voters"]) == {id_mara, id_rey}
    assert body["cell_id"] == cell_id
    assert body["votes"] == {}


def test_governance_routes_do_not_accept_a_db_path_parameter():
    """No governance route (or any of its dependencies) may expose a
    db_path query parameter to the client."""
    for route in app.routes:
        if isinstance(route, APIRoute) and "/governance" in route.path:
            names = {p.name for p in route.dependant.query_params}
            for dep in route.dependant.dependencies:
                names |= {p.name for p in dep.query_params}
            assert "db_path" not in names, f"{route.path} exposes db_path"


def test_db_path_query_value_is_ignored_not_opened(client_with_db, tmp_path):
    """Sending ?db_path= must not make the server open that file: the vote
    is still created in the app database and the pointed-at file is never
    created as a SQLite database."""
    client, app_db = client_with_db
    csrf = _csrf(client)
    token = register_user(client, "iris-180", TEST_PASSWORD)
    h = {**csrf, "Authorization": f"Bearer {token}"}
    me = client.get("/auth/me", headers=h).json()["id"]

    r = client.post("/cells/", json={"name": "Iris Cell 180"}, headers=h)
    assert r.status_code == 200, r.text
    cell_id = r.json()["id"]

    decoy = str(tmp_path / "decoy.db")
    r = client.post(
        "/api/governance/votes/create?db_path=" + decoy,
        json={"proposal_id": "prop-180b", "cell_id": cell_id},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert set(r.json()["eligible_voters"]) == {me}

    # The vote must live in the app database, not the decoy
    conn = sqlite3.connect(app_db)
    row = conn.execute(
        "SELECT cell_id FROM vote_sessions WHERE proposal_id = 'prop-180b'"
    ).fetchone()
    conn.close()
    assert row is not None and row[0] == cell_id

    import os

    if os.path.exists(decoy):
        conn = sqlite3.connect(decoy)
        tables = [
            t[0]
            for t in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        ]
        conn.close()
        assert "vote_sessions" not in tables, "server wrote into client-named db"
    else:
        assert not os.path.exists(decoy)
