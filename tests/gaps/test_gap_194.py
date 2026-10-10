"""GAP-194: resilience metrics must use the standard auth middleware.

- Network health endpoints must reject anonymous requests (401).
- Cell health endpoints must require steward-level trust (403 for a
  valid-but-low-trust user) via the standard require_steward dependency.
- The router must not use the cells API's bespoke get_current_user.
"""
import inspect
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.api.resilience_metrics as resilience_api
from app.api.resilience_metrics import router as resilience_router

from .resilience_db_helpers import make_main_db

AUTH_DB_SQL = """
CREATE TABLE users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT UNIQUE,
    created_at TEXT NOT NULL,
    last_login TEXT,
    settings TEXT DEFAULT '{}'
);
CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    token TEXT UNIQUE NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()

    # The router opens data/cells.db relative to the working directory
    make_main_db(
        tmp_path / "data" / "cells.db",
        cells=["C1"],
        memberships=[("C1", "user-low", "member", True)],
    )

    # Session store used by the standard auth service (get_db via DB_PATH)
    auth_db = tmp_path / "auth.db"
    conn = sqlite3.connect(str(auth_db))
    conn.executescript(AUTH_DB_SQL)
    now = datetime.now(timezone.utc).isoformat()
    expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    conn.execute(
        """INSERT INTO users (id, name, email, created_at, last_login, settings)
           VALUES ('user-low', 'Low Trust', 'low@example.test', ?, ?, '{}')""",
        (now, now),
    )
    conn.execute(
        """INSERT INTO sessions (id, user_id, token, expires_at, created_at)
           VALUES ('s-low', 'user-low', 'tok-low', ?, ?)""",
        (expires, now),
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("DB_PATH", str(auth_db))

    app = FastAPI()
    app.include_router(resilience_router)
    return TestClient(app)


def test_network_health_rejects_anonymous(client):
    assert client.get("/resilience/network/health").status_code == 401


def test_network_health_history_rejects_anonymous(client):
    assert client.get("/resilience/network/health/history").status_code == 401


def test_network_health_allowed_for_authenticated_member(client):
    response = client.get(
        "/resilience/network/health",
        headers={"Authorization": "Bearer tok-low"},
    )
    assert response.status_code == 200
    assert "overall_score" in response.json()


def test_cell_health_requires_steward_trust(client):
    # Valid session, but the user has no vouch chain -> trust < 0.9
    response = client.get(
        "/resilience/cells/C1/health",
        headers={"Authorization": "Bearer tok-low"},
    )
    assert response.status_code == 403


def test_cell_health_compute_requires_steward_trust(client):
    response = client.post(
        "/resilience/cells/C1/health/compute",
        json={},
        headers={"Authorization": "Bearer tok-low"},
    )
    assert response.status_code == 403


def test_router_does_not_use_cells_api_auth():
    import app.api.cells as cells_api

    source = inspect.getsource(resilience_api)
    assert "from app.api.cells import" not in source, (
        "resilience metrics must not import auth helpers from app.api.cells"
    )
    assert not hasattr(resilience_api, "get_current_user") or (
        resilience_api.get_current_user is not cells_api.get_current_user
    )


def test_high_trust_user_cannot_read_another_cells_health(client, monkeypatch, tmp_path):
    """Trust >= 0.9 is not enough: you must be a steward OF THIS cell."""
    import os
    from unittest.mock import Mock
    from app.services.web_of_trust_service import WebOfTrustService
    monkeypatch.setattr(WebOfTrustService, "compute_trust_score", lambda self, uid: Mock(computed_trust=0.95))

    conn = sqlite3.connect(os.environ["DB_PATH"])
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS cell_memberships (
            cell_id TEXT, user_id TEXT, role TEXT, is_active INTEGER);
        INSERT INTO cell_memberships VALUES ('C1', 'user-low', 'member', 1);
    """)
    conn.commit()

    r = client.get("/resilience/cells/C1/health", headers={"Authorization": "Bearer tok-low"})
    assert r.status_code == 403, "a trusted member who is not C1's steward must not see C1's vulnerability data"

    conn.execute("UPDATE cell_memberships SET role = 'steward' WHERE user_id = 'user-low'")
    conn.commit(); conn.close()
    r = client.post("/resilience/cells/C1/health/compute", json={}, headers={"Authorization": "Bearer tok-low"})
    assert r.status_code != 403
