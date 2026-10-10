"""GAP-074: Commons Router cache state still hardcoded mock data.

`CommonsRouterAgent._get_cache_state()` contained a verbatim
"TODO: Query actual cache state from database" and returned hardcoded
values (used_mb=800, bundle_count=150, fabricated priority/topic
breakdowns) regardless of what was actually in the bundles table. Every
eviction/priority proposal was therefore built on fabricated numbers,
and with mock used_mb=800 < default cache_budget_mb=1024 the eviction
proposal could never fire even when the real cache was over budget.

Acceptance (from triage): seed the bundles table (app/database/db.py
schema) with 3 rows whose sizeBytes sum to 2,097,152 (2MB) with distinct
priority/topic values; construct CommonsRouterAgent(cache_budget_mb=1)
against that DB and await agent._get_cache_state(). Assert used_mb == 2.0
(derived from SUM(sizeBytes)), bundle_count == 3, and
bundles_by_priority/bundles_by_topic match the seeded rows. Secondary:
with the seeded cache exceeding cache_budget_mb, await agent.analyze()
must produce a ProposalType.CACHE_EVICTION proposal.
"""
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest_asyncio

from app.agents.commons_router import CommonsRouterAgent
from app.agents.framework import ProposalType
from tests.conftest import init_test_db


MB = 1024 * 1024

# 3 bundles summing to exactly 2,097,152 bytes (2MB) with distinct
# priority and topic values.
SEED_BUNDLES = [
    # (bundleId, queue, priority, topic, sizeBytes, created_days_ago)
    ("b:seed-emergency", "inbox", "emergency", "mutual-aid", 1 * MB, 10),
    ("b:seed-low", "inbox", "low", "knowledge", 0.5 * MB, 20),
    ("b:seed-normal", "inbox", "normal", "coordination", 0.5 * MB, 5),
]


def _seed_bundles(db_path: str) -> None:
    now = datetime.now(timezone.utc)
    conn = sqlite3.connect(db_path)
    try:
        for bundle_id, queue, priority, topic, size_bytes, days_ago in SEED_BUNDLES:
            created = now - timedelta(days=days_ago)
            conn.execute(
                """
                INSERT OR REPLACE INTO bundles (
                    bundleId, queue, createdAt, expiresAt, priority, audience,
                    topic, tags, payloadType, payload, hopLimit, hopCount,
                    receiptPolicy, signature, authorPublicKey, sizeBytes,
                    addedToQueueAt
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bundle_id,
                    queue,
                    created.isoformat(),
                    (now + timedelta(days=30)).isoformat(),
                    priority,
                    "public",
                    topic,
                    "[]",
                    "application/json",
                    "{}",
                    10,
                    0,
                    "none",
                    "test-sig",
                    "test-pk",
                    size_bytes,
                    created.isoformat(),
                ),
            )
        conn.commit()
    finally:
        conn.close()


@pytest_asyncio.fixture
async def router_agent(tmp_path):
    db_path = str(tmp_path / "gap074.db")
    init_test_db(db_path)
    _seed_bundles(db_path)

    old_db_path = os.environ.get("DB_PATH")
    os.environ["DB_PATH"] = db_path

    import app.database.db as db_module

    db_module._db_connection = None

    yield CommonsRouterAgent(cache_budget_mb=1)

    from app.database.db import close_db

    await close_db()
    db_module._db_connection = None

    if old_db_path:
        os.environ["DB_PATH"] = old_db_path
    elif "DB_PATH" in os.environ:
        del os.environ["DB_PATH"]

    Path(db_path).unlink(missing_ok=True)


async def test_cache_state_reads_real_bundles_table(router_agent):
    """used_mb/bundle_count/breakdowns must come from SUM(sizeBytes) and
    GROUP BY on the seeded rows — not the old hardcoded 800/150 mock."""
    state = await router_agent._get_cache_state()

    assert state["used_mb"] == 2.0, (
        f"used_mb must be derived from SUM(sizeBytes)=2097152 bytes, got {state['used_mb']!r}"
    )
    assert state["bundle_count"] == 3, (
        f"bundle_count must count the 3 seeded rows, got {state['bundle_count']!r}"
    )
    assert state["bundles_by_priority"] == {"emergency": 1, "low": 1, "normal": 1}, (
        f"bundles_by_priority must match seeded rows, got {state['bundles_by_priority']!r}"
    )
    assert state["bundles_by_topic"] == {"mutual-aid": 1, "knowledge": 1, "coordination": 1}, (
        f"bundles_by_topic must match seeded rows, got {state['bundles_by_topic']!r}"
    )


async def test_analyze_proposes_eviction_when_real_cache_over_budget(router_agent):
    """With the real cache at 2MB and a 1MB budget, analyze() must emit a
    CACHE_EVICTION proposal carrying the real (not mocked) cache state."""
    proposals = await router_agent.analyze()

    evictions = [p for p in proposals if p.proposal_type == ProposalType.CACHE_EVICTION]
    assert evictions, (
        "cache is 2MB with a 1MB budget, so analyze() must propose an eviction; "
        f"got proposal types {[p.proposal_type for p in proposals]}"
    )

    proposal = evictions[0]
    assert proposal.data["cache_state"]["used_mb"] == 2.0
    assert proposal.data["cache_state"]["bundle_count"] == 3
    assert proposal.data["overage_mb"] == 1.0
    assert proposal.data["target_free_mb"] > 0
