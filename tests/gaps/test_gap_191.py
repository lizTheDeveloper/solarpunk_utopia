"""GAP-191: Cells API must authenticate via the shared auth middleware.

- app.api.cells must not define its own get_current_user helper.
- The user dependency of every protected endpoint must resolve to a callable
  from app.auth.middleware (require_auth / require_user_id), not a local one.
- Behaviour: anonymous callers get 401, and the session's user (not any
  client-supplied id) is what gets recorded as the cell creator.
"""
import inspect
import os
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.params import Depends as DependsParam
from fastapi.testclient import TestClient

import app.api.cells as cells_api
from app.api.cells import router as cells_router

from .helpers import seed_app_db

PROTECTED = ("create_cell", "invite_to_cell", "accept_cell_invitation", "get_my_cells")


def test_cells_defines_no_local_get_current_user():
    assert not hasattr(cells_api, "get_current_user"), (
        "app.api.cells must not define its own auth helper"
    )


def test_protected_endpoints_use_standard_middleware():
    for name in PROTECTED:
        fn = getattr(cells_api, name)
        param = inspect.signature(fn).parameters["user_id"]
        assert isinstance(param.default, DependsParam), f"{name} has no Depends user param"
        dep = param.default.dependency
        assert dep.__module__ == "app.auth.middleware", (
            f"{name} authenticates via {dep.__module__}.{dep.__name__}, "
            "expected the standard app.auth.middleware dependency"
        )


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    db_path = tmp_path / "data" / "gap191.db"
    tokens = seed_app_db(
        str(db_path),
        cell_id="cell-1",
        members=("u1",),
        extra_users=("u2",),
    )
    monkeypatch.setenv("DB_PATH", str(db_path))
    app = FastAPI()
    app.include_router(cells_router)
    return TestClient(app, raise_server_exceptions=False), tokens


def test_create_cell_requires_auth(client):
    c, _ = client
    r = c.post("/cells/", json={"name": "Anonymous Cell"})
    assert r.status_code == 401


def test_my_cells_requires_auth(client):
    c, _ = client
    assert c.get("/cells/my/cells").status_code == 401


def test_invite_requires_auth(client):
    c, _ = client
    r = c.post("/cells/cell-1/invite", json={"invitee_id": "u2"})
    assert r.status_code == 401


def test_accept_invitation_requires_auth(client):
    c, _ = client
    r = c.post("/cells/cell-1/invitations/some-id/accept")
    assert r.status_code == 401


def test_create_cell_records_session_identity(client):
    """The recorded steward must be the authenticated session's user."""
    c, tokens = client
    r = c.post(
        "/cells/",
        json={"name": "Riverside"},
        headers={"Authorization": f"Bearer {tokens['u1']}"},
    )
    assert r.status_code == 200, r.text
    cell_id = r.json()["id"]

    conn = sqlite3.connect(os.environ["DB_PATH"])
    row = conn.execute(
        "SELECT user_id FROM cell_memberships WHERE cell_id = ? AND role = 'steward'",
        (cell_id,),
    ).fetchone()
    conn.close()
    assert row is not None and row[0] == "u1"


def test_my_cells_scoped_to_caller(client):
    c, tokens = client
    r = c.get("/cells/my/cells", headers={"Authorization": f"Bearer {tokens['u1']}"})
    assert r.status_code == 200, r.text
    assert [cell["id"] for cell in r.json()] == ["cell-1"]

    # u2 has no memberships
    r = c.get("/cells/my/cells", headers={"Authorization": f"Bearer {tokens['u2']}"})
    assert r.status_code == 200, r.text
    assert r.json() == []
