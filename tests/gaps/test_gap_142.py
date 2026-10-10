"""
GAP-142 acceptance test: governance voting must use actual cell membership
from the same database the app uses.

Root cause under test:
- get_governance_service() defaulted to "app/data/commune.db", a file the
  app never creates, so every create_vote through the app's DI wiring
  crashed (OperationalError: unable to open database file).
- app/main.py never mounted app/api/governance.py, so the
  /api/governance/votes/* endpoints did not exist (404).

Passes when the governance repository reads from the same database as the
cells system and the endpoint is reachable.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.governance_service import get_governance_service

from tests.gaps.helpers import seed_app_db

CELL_ID = "cell-1"
EXPECTED_VOTERS = {"u1", "u2", "u3"}


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


@pytest.mark.asyncio
async def test_create_vote_resolves_real_cell_membership_through_app_di(
    tmp_path, monkeypatch
):
    """The app's own DI helper must produce a service whose create_vote
    reads the real cell_memberships rows from the app's database."""
    db_path = str(tmp_path / "app.db")
    seed_app_db(db_path)
    monkeypatch.setenv("DB_PATH", db_path)

    service = get_governance_service()
    session = await service.create_vote(proposal_id="p1", cell_id=CELL_ID)

    assert set(session.eligible_voters) == EXPECTED_VOTERS


def test_create_vote_endpoint_mounted_and_uses_real_membership(
    tmp_path, monkeypatch
):
    """POST /api/governance/votes/create must exist on the running app and
    the created session's eligible voters must be the cell's real members."""
    db_path = str(tmp_path / "app.db")
    tokens = seed_app_db(db_path)
    monkeypatch.setenv("DB_PATH", db_path)

    client = TestClient(app)
    headers = {**_csrf(client), "Authorization": f"Bearer {tokens['u1']}"}
    resp = client.post(
        "/api/governance/votes/create",
        json={"proposal_id": "p1", "cell_id": CELL_ID},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert set(resp.json()["eligible_voters"]) == EXPECTED_VOTERS


def test_governance_routes_do_not_accept_a_db_path_parameter():
    """A client must never be able to choose which database file the server opens."""
    from app.main import app
    from fastapi.routing import APIRoute
    for route in app.routes:
        if isinstance(route, APIRoute) and "/governance" in route.path:
            names = {p.name for p in route.dependant.query_params}
            for dep in route.dependant.dependencies:
                names |= {p.name for p in dep.query_params}
            assert "db_path" not in names, f"{route.path} exposes db_path"
