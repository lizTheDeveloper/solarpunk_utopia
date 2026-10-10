"""Shared fixtures for agent settings/stats/run gap acceptance tests.

Drives the real agents router (app.api.agents) against a temp database:
- DB_PATH points the app's aiosqlite global (auth users/sessions,
  agent_settings, agent_runs, proposals) at a throwaway per-test file.
- chdir into tmp_path so the vouch repository (data/solarpunk.db) is isolated.
- Two users with real session rows: a high-trust steward and a low-trust
  member. Trust itself is supplied per-test by monkeypatching
  WebOfTrustService.compute_trust_score (the established pattern in
  tests/gaps/test_gap_194.py and tests/unit/test_require_steward.py).
"""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.agents import router as agents_router
from tests.conftest import init_test_db

AUTH_SQL = """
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

STEWARD = ("u-steward", "tok-steward")
MEMBER = ("u-member", "tok-member")


def make_agent_api_db(tmp_path, name: str = "agent_api") -> str:
    """Temp DB with the full app schema plus two authenticated users."""
    db_path = str(tmp_path / f"{name}.db")
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(AUTH_SQL)
        now = datetime.now(timezone.utc).isoformat()
        expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
        for uid, uname, tok in (
            (STEWARD[0], "Steward", STEWARD[1]),
            (MEMBER[0], "Member", MEMBER[1]),
        ):
            conn.execute(
                "INSERT INTO users (id, name, email, created_at, last_login, settings) "
                "VALUES (?, ?, ?, ?, ?, '{}')",
                (uid, uname, f"{uname.lower()}@example.test", now, now),
            )
            conn.execute(
                "INSERT INTO sessions (id, user_id, token, expires_at, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (f"s-{uid}", uid, tok, expires, now),
            )
        conn.commit()
    finally:
        conn.close()
    # init_test_db's CREATE TABLE IF NOT EXISTS users keeps the full schema
    # above and adds everything else (agent_settings, agent_runs, proposals,
    # migrations 001-018).
    init_test_db(db_path)
    return db_path


@pytest.fixture
def agent_api(tmp_path, monkeypatch):
    """Real agents router + temp DB. Yields {"client": TestClient, "db_path": str}."""
    import app.database.db as db_module

    db_path = make_agent_api_db(tmp_path)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir(exist_ok=True)
    monkeypatch.setenv("DB_PATH", db_path)

    app = FastAPI()
    app.include_router(agents_router)
    client = TestClient(app)

    yield {"client": client, "db_path": db_path}

    # Drop the reference; the aiosqlite connection was created on the
    # TestClient portal thread and the temp DB file is disposable.
    db_module._db_connection = None


def steward_trust(monkeypatch) -> None:
    """Give the calling user steward-level trust (>= 0.9)."""
    from unittest.mock import Mock

    from app.services.web_of_trust_service import WebOfTrustService

    monkeypatch.setattr(
        WebOfTrustService,
        "compute_trust_score",
        lambda self, uid: Mock(computed_trust=0.95),
    )


def auth_header(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}
