"""GAP-192: Steward dashboard must use the standard auth middleware.

- app.api.steward_dashboard must not import get_current_user from app.api.cells.
- The user dependency on both endpoints must resolve to a callable from
  app.auth.middleware (the established pattern), not a cells-local helper.
- Behaviour: anonymous callers get 401; a logged-in user only sees the cells
  they steward.
"""
import inspect
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.params import Depends as DependsParam
from fastapi.testclient import TestClient

import app.api.steward_dashboard as sd
from app.api.steward_dashboard import router as steward_router

from .helpers import seed_app_db


def _user_dependency(fn):
    """Return the dependency callable bound to the endpoint's user parameter."""
    param = inspect.signature(fn).parameters["user_id"]
    assert isinstance(param.default, DependsParam), f"{fn.__name__} has no Depends user param"
    return param.default.dependency


def test_no_cells_api_auth_import():
    source = inspect.getsource(sd)
    assert "from .cells import get_current_user" not in source, (
        "steward dashboard must not import auth from app.api.cells"
    )
    assert "from app.api.cells import" not in source


def test_endpoint_auth_dependencies_resolve_to_standard_middleware():
    for fn in (sd.get_steward_dashboard, sd.get_managed_cells):
        dep = _user_dependency(fn)
        assert dep.__module__ == "app.auth.middleware", (
            f"{fn.__name__} authenticates via {dep.__module__}.{dep.__name__}, "
            "expected the standard app.auth.middleware dependency"
        )


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    db_path = tmp_path / "data" / "gap192.db"
    tokens = seed_app_db(
        str(db_path),
        cell_id="cell-1",
        members=("u1", "u2"),
        extra_users=("u3",),
    )
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE cell_memberships SET role = 'steward' WHERE user_id = 'u1'")
    conn.commit()
    conn.close()

    monkeypatch.setenv("DB_PATH", str(db_path))
    app = FastAPI()
    app.include_router(steward_router)
    return TestClient(app, raise_server_exceptions=False), tokens


def test_managed_cells_rejects_anonymous(client):
    c, _ = client
    assert c.get("/steward/cells/managed").status_code == 401


def test_dashboard_rejects_anonymous(client):
    c, _ = client
    assert c.get("/steward/dashboard/cell-1").status_code == 401


def test_managed_cells_scoped_to_caller(client):
    c, tokens = client
    r = c.get("/steward/cells/managed", headers={"Authorization": f"Bearer {tokens['u1']}"})
    assert r.status_code == 200, r.text
    assert [cell["id"] for cell in r.json()] == ["cell-1"]

    # u3 is not a steward anywhere
    r = c.get("/steward/cells/managed", headers={"Authorization": f"Bearer {tokens['u3']}"})
    assert r.status_code == 200, r.text
    assert r.json() == []
