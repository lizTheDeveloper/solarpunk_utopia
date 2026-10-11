"""Repository for groups formed on this node (GAP-160).

Groups created via the group formation protocol are persisted here so that
membership and shared-key state can be verified. Authorization for group
actions fails closed: a group unknown to this node cannot be acted on.

Roles:
- "steward": founding member (the formation protocol requires >= 3 founders
  precisely for collective stewardship)
- "member": joined later via invitation or QR
"""
import hmac
import json
import sqlite3
from datetime import datetime, UTC
from typing import Dict, List, Optional


class GroupRepository:
    """Database access for groups and group membership."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_tables()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_tables(self):
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS groups (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    shared_key TEXT NOT NULL,
                    parent_group_id TEXT,
                    formation_method TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    metadata TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS group_members (
                    group_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'member',
                    joined_at TEXT NOT NULL,
                    PRIMARY KEY (group_id, user_id)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_group_members_user ON group_members(user_id)"
            )
            conn.commit()

    def group_exists(self, group_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM groups WHERE id = ?", (group_id,)
            ).fetchone()
        return row is not None

    def save_group(
        self,
        group_id: str,
        name: str,
        shared_key: str,
        members: Dict[str, str],
        parent_group_id: Optional[str] = None,
        formation_method: str = "physical_key_exchange",
        status: str = "active",
        metadata: Optional[Dict] = None,
    ):
        """Insert a group and its members. `members` maps user_id -> role."""
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO groups (
                    id, name, shared_key, parent_group_id,
                    formation_method, status, metadata, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    group_id,
                    name,
                    shared_key,
                    parent_group_id,
                    formation_method,
                    status,
                    json.dumps(metadata or {}),
                    now,
                ),
            )
            for user_id, role in members.items():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO group_members (group_id, user_id, role, joined_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (group_id, user_id, role, now),
                )
            conn.commit()

    def add_member(self, group_id: str, user_id: str, role: str = "member") -> bool:
        """Add a member to a known group. Returns False if the group is unknown."""
        if not self.group_exists(group_id):
            return False
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO group_members (group_id, user_id, role, joined_at)
                VALUES (?, ?, ?, ?)
                """,
                (group_id, user_id, role, now),
            )
            conn.commit()
        return True

    def remove_member(self, group_id: str, user_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM group_members WHERE group_id = ? AND user_id = ?",
                (group_id, user_id),
            )
            conn.commit()

    def get_role(self, group_id: str, user_id: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT role FROM group_members WHERE group_id = ? AND user_id = ?",
                (group_id, user_id),
            ).fetchone()
        return row["role"] if row else None

    def is_member(self, group_id: str, user_id: str) -> bool:
        return self.get_role(group_id, user_id) is not None

    def get_member_roles(self, group_id: str) -> Dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT user_id, role FROM group_members WHERE group_id = ? ORDER BY joined_at, user_id",
                (group_id,),
            ).fetchall()
        return {row["user_id"]: row["role"] for row in rows}

    def get_group_key(self, group_id: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT shared_key FROM groups WHERE id = ?", (group_id,)
            ).fetchone()
        return row["shared_key"] if row else None

    def verify_group_key(self, group_id: str, shared_key: str) -> bool:
        """Constant-time comparison against the stored group key."""
        stored = self.get_group_key(group_id)
        if stored is None or not shared_key:
            return False
        return hmac.compare_digest(stored.encode("utf-8"), shared_key.encode("utf-8"))

    def set_group_key(self, group_id: str, shared_key: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE groups SET shared_key = ? WHERE id = ?",
                (shared_key, group_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def get_group(self, group_id: str) -> Optional[Dict]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM groups WHERE id = ?", (group_id,)
            ).fetchone()
        return dict(row) if row else None
