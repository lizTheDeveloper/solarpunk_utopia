"""Shared helpers for per-gap acceptance tests.

These seed a fully-migrated app database (every SQL migration in
app/database/migrations applied, the same file the app itself uses via
the DB_PATH environment variable / app.database.db.DB_PATH) so tests can
drive the real app wiring end to end.
"""

import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

from tests.conftest import init_test_db


def seed_app_db(
    db_path: str,
    cell_id: str = "cell-1",
    members=("u1", "u2", "u3"),
    extra_users=(),
) -> dict:
    """Create a fully-migrated app database with one cell and its members.

    - Creates the full users/sessions schema from app/database/db.py first
      (init_test_db only creates a minimal users table that the auth
      service's JOIN queries do not match), then applies every migration.
    - Inserts `cell_id` with `members` as active cell_memberships rows.
    - Creates users + one valid session token per user (members and
      extra_users).

    Returns {user_id: session_token}.
    """
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT UNIQUE,
            created_at TEXT NOT NULL,
            last_login TEXT,
            settings TEXT DEFAULT '{}'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            token TEXT UNIQUE NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()

    init_test_db(db_path)

    now = datetime.now(timezone.utc).isoformat()
    expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    all_users = list(dict.fromkeys(list(members) + list(extra_users)))

    conn = sqlite3.connect(db_path)
    for user_id in all_users:
        conn.execute(
            "INSERT INTO users (id, name, created_at) VALUES (?, ?, ?)",
            (user_id, user_id, now),
        )
    conn.execute(
        """
        INSERT INTO cells (
            id, name, created_at, member_count, max_members, is_accepting_members
        ) VALUES (?, ?, ?, ?, 50, 1)
        """,
        (cell_id, "Test Cell", now, len(members)),
    )
    for user_id in members:
        conn.execute(
            """
            INSERT INTO cell_memberships (
                id, cell_id, user_id, role, joined_at, is_active
            ) VALUES (?, ?, ?, 'member', ?, 1)
            """,
            (str(uuid.uuid4()), cell_id, user_id, now),
        )
    tokens = {}
    for user_id in all_users:
        token = f"tok-{user_id}"
        conn.execute(
            """
            INSERT INTO sessions (id, user_id, token, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (f"session-{user_id}", user_id, token, expires, now),
        )
        tokens[user_id] = token
    conn.commit()
    conn.close()
    return tokens
