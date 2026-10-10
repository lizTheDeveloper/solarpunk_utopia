"""Shared environment helpers for valueflows_node gap acceptance tests.

Drives the real FastAPI app against temporary databases:
- The ValueFlows SQLite DB is swapped into the app's global singleton.
- The auth SQLite DB (users/sessions) is pointed at via the DB_PATH env var,
  which app.database.db.get_db() explicitly respects for testing.
"""
import asyncio
import os
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]

USERS_TABLE = """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT UNIQUE,
        created_at TEXT NOT NULL,
        last_login TEXT,
        settings TEXT DEFAULT '{}'
    )
"""

SESSIONS_TABLE = """
    CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        token TEXT UNIQUE NOT NULL,
        expires_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
"""


@pytest.fixture
def vf_env(tmp_path):
    """Real valueflows_node app backed by temp databases.

    Yields a dict with:
      vf_db_path: path of the temp ValueFlows SQLite database
      vf_db: the VFDatabase instance installed as the app's global singleton
    """
    import valueflows_node.app.database as vfdb
    from valueflows_node.app.database import VFDatabase

    vf_db_path = str(tmp_path / "valueflows_test.db")
    vf_db = VFDatabase(vf_db_path)
    vf_db.connect()
    vf_db.initialize_schema()

    old_vf_instance = vfdb._db_instance
    vfdb._db_instance = vf_db

    auth_db_path = str(tmp_path / "auth_test.db")
    conn = sqlite3.connect(auth_db_path)
    try:
        conn.execute(USERS_TABLE)
        conn.execute(SESSIONS_TABLE)
        conn.commit()
    finally:
        conn.close()

    old_db_path = os.environ.get("DB_PATH")
    os.environ["DB_PATH"] = auth_db_path

    yield {"vf_db_path": vf_db_path, "vf_db": vf_db}

    try:
        vf_db.close()
    except sqlite3.ProgrammingError:
        # The app's endpoint calls reconnected from the TestClient's portal
        # thread; SQLite connections cannot be closed cross-thread. Drop the
        # reference and let the connection object be collected with the
        # temporary database file.
        vf_db.conn = None
    finally:
        vfdb._db_instance = old_vf_instance
        if old_db_path is None:
            os.environ.pop("DB_PATH", None)
        else:
            os.environ["DB_PATH"] = old_db_path


def register_user(name: str):
    """Register (or login) a user through the real AuthService.

    Returns (user, token) where token is a valid session token.
    """
    from valueflows_node.app.auth.models import UserCreate
    from valueflows_node.app.auth.service import get_auth_service

    async def _run():
        return await get_auth_service().register(UserCreate(name=name))

    login = asyncio.run(_run())
    return login.user, login.token


def seed_agent(vf_env, agent_id: str, name: str) -> None:
    """Seed an agents row (satisfies FK from commitments/exchanges)."""
    conn = sqlite3.connect(vf_env["vf_db_path"])
    try:
        conn.execute(
            "INSERT INTO agents (id, name, agent_type, created_at) VALUES (?, ?, 'person', ?)",
            (agent_id, name, datetime.now().isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def seed_resource_spec(vf_env, spec_id: str, category: str = "food") -> None:
    """Seed a resource_specs row (satisfies FK from commitments/exchanges)."""
    conn = sqlite3.connect(vf_env["vf_db_path"])
    try:
        conn.execute(
            "INSERT INTO resource_specs (id, name, category, created_at) VALUES (?, ?, ?, ?)",
            (spec_id, spec_id.split(":")[-1], category, datetime.now().isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def fetch_rows(vf_env, query: str, params: tuple = ()):
    """Raw SELECT against the temp ValueFlows DB (independent connection)."""
    conn = sqlite3.connect(vf_env["vf_db_path"])
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()
