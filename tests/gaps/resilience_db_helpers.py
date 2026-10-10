"""Shared DB builders for resilience-metrics gap acceptance tests.

Builds real SQLite databases (main cells DB, vouch DB, ValueFlows DB) from
the project's actual schemas so gap tests exercise real behaviour.
"""
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VF_SCHEMA = REPO_ROOT / "valueflows_node" / "app" / "database" / "vf_schema.sql"

# Main (cells) DB: cells + memberships from migration 001, plus the
# listings/matches tables the resilience queries join against (same
# definitions as the ValueFlows schema), plus vouches (the service reads
# them from the main DB when vouch_db_path is not given).
MAIN_DB_SQL = """
CREATE TABLE IF NOT EXISTS cells (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    location_lat REAL,
    location_lon REAL,
    radius_km REAL DEFAULT 5.0,
    created_at TEXT NOT NULL,
    member_count INTEGER DEFAULT 0,
    max_members INTEGER DEFAULT 50,
    is_accepting_members INTEGER DEFAULT 1,
    settings TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS cell_memberships (
    id TEXT PRIMARY KEY,
    cell_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    role TEXT DEFAULT 'member',
    joined_at TEXT NOT NULL,
    vouched_by TEXT,
    term_start_date TEXT,
    term_end_date TEXT,
    is_active INTEGER DEFAULT 1,
    UNIQUE(cell_id, user_id)
);
CREATE TABLE IF NOT EXISTS listings (
    id TEXT PRIMARY KEY,
    listing_type TEXT NOT NULL,
    resource_spec_id TEXT NOT NULL,
    agent_id TEXT,
    anonymous INTEGER NOT NULL DEFAULT 0,
    location_id TEXT,
    quantity REAL NOT NULL DEFAULT 1.0,
    unit TEXT NOT NULL DEFAULT 'items',
    available_from TEXT,
    available_until TEXT,
    title TEXT,
    description TEXT,
    image_url TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    resource_instance_id TEXT,
    community_id TEXT,
    visibility TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    author TEXT,
    signature TEXT
);
CREATE TABLE IF NOT EXISTS matches (
    id TEXT PRIMARY KEY,
    offer_id TEXT NOT NULL,
    need_id TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    receiver_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'suggested',
    provider_approved INTEGER NOT NULL DEFAULT 0,
    receiver_approved INTEGER NOT NULL DEFAULT 0,
    provider_approved_at TEXT,
    receiver_approved_at TEXT,
    match_score REAL,
    match_reason TEXT,
    proposed_quantity REAL,
    proposed_unit TEXT,
    community_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    author TEXT,
    signature TEXT
);
CREATE TABLE IF NOT EXISTS vouches (
    id TEXT PRIMARY KEY,
    voucher_id TEXT NOT NULL,
    vouchee_id TEXT NOT NULL,
    context TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked INTEGER DEFAULT 0,
    revoked_at TEXT,
    revoked_reason TEXT,
    UNIQUE(voucher_id, vouchee_id)
);
"""

VOUCH_DB_SQL = """
CREATE TABLE IF NOT EXISTS vouches (
    id TEXT PRIMARY KEY,
    voucher_id TEXT NOT NULL,
    vouchee_id TEXT NOT NULL,
    context TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked INTEGER DEFAULT 0,
    revoked_at TEXT,
    revoked_reason TEXT,
    UNIQUE(voucher_id, vouchee_id)
);
"""


def utc_iso(delta_days: float = 0.0) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=delta_days)).isoformat()


def make_main_db(
    path,
    cells=None,
    memberships=None,
):
    """Build the main cells DB.

    cells: list of cell ids
    memberships: list of (cell_id, user_id, role, is_active)
    """
    conn = sqlite3.connect(str(path))
    conn.executescript(MAIN_DB_SQL)
    now = utc_iso()
    for cell_id in cells or []:
        conn.execute(
            "INSERT INTO cells (id, name, created_at) VALUES (?, ?, ?)",
            (cell_id, f"Cell {cell_id}", now),
        )
    for i, (cell_id, user_id, role, is_active) in enumerate(memberships or []):
        conn.execute(
            """INSERT INTO cell_memberships
               (id, cell_id, user_id, role, joined_at, is_active)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (f"m-{i}", cell_id, user_id, role, now, 1 if is_active else 0),
        )
    conn.commit()
    conn.close()
    return str(path)


def make_vouch_db(path, vouches=None):
    """Build a vouches DB. vouches: list of (voucher_id, vouchee_id, revoked)."""
    conn = sqlite3.connect(str(path))
    conn.executescript(VOUCH_DB_SQL)
    for i, entry in enumerate(vouches or []):
        if len(entry) == 3:
            voucher_id, vouchee_id, revoked = entry
        else:
            voucher_id, vouchee_id = entry
            revoked = 0
        conn.execute(
            """INSERT INTO vouches (id, voucher_id, vouchee_id, context, created_at, revoked)
               VALUES (?, ?, ?, 'test', ?, ?)""",
            (f"v-{i}", voucher_id, vouchee_id, utc_iso(), revoked),
        )
    conn.commit()
    conn.close()
    return str(path)


def make_vf_db(path, agents=None, exchanges=None):
    """Build a ValueFlows DB from the real vf_schema.sql.

    agents: list of agent ids (created as person agents)
    exchanges: list of (provider_id, receiver_id, days_ago, quantity)
               all inserted as status='completed'
    """
    conn = sqlite3.connect(str(path))
    conn.executescript(VF_SCHEMA.read_text())
    now = utc_iso()
    for agent_id in agents or []:
        conn.execute(
            """INSERT INTO agents (id, name, agent_type, created_at)
               VALUES (?, ?, 'person', ?)""",
            (agent_id, f"agent-{agent_id}", now),
        )
    conn.execute(
        """INSERT INTO resource_specs (id, name, category, created_at)
           VALUES ('spec-test', 'test resource', 'other', ?)""",
        (now,),
    )
    for i, (provider_id, receiver_id, days_ago, quantity) in enumerate(exchanges or []):
        conn.execute(
            """INSERT INTO exchanges
               (id, provider_id, receiver_id, resource_spec_id, quantity, unit,
                status, created_at, updated_at)
               VALUES (?, ?, ?, 'spec-test', ?, 'items', 'completed', ?, ?)""",
            (f"ex-{i}", provider_id, receiver_id, quantity, utc_iso(days_ago), utc_iso(days_ago)),
        )
    conn.commit()
    conn.close()
    return str(path)
