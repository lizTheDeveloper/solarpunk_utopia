"""GAP-078: Proposal Executor Cache/Forwarding Services Not Integrated.

`ProposalExecutor._execute_cache_eviction`, `_execute_cache_priority` and
`_execute_forwarding_policy` were log-only facades: each did one
`logger.info` and returned a dict echoing proposal.data, with a verbatim
"# TODO: Integrate with CacheService/ForwardingService". The module never
imported or called CacheService or ForwardingService, so an approved
cache-eviction/priority/forwarding proposal was reported successfully
executed while doing nothing to the cache or forwarding state.

Acceptance (from triage): build approved proposals for
CACHE_EVICTION / CACHE_PRIORITY / FORWARDING_POLICY and call
`await ProposalExecutor().execute_proposal(p)` against a real temp bundles
DB over budget. The eviction must actually delete bundles and report a
real evicted count / post-eviction cache size; the priority and
forwarding policies must produce a real, observable state mutation via
the services — not an echo of proposal.data.
"""
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest_asyncio

from app.agents.framework import Proposal, ProposalStatus, ProposalType
from app.services.proposal_executor import ProposalExecutor
from tests.conftest import init_test_db


MB = 1024 * 1024


def _seed_bundles(db_path: str) -> None:
    """2MB of cached bundles; eviction of 1MB must free exactly the two
    oldest evictable ones (low, then normal) while protecting the
    emergency bundle and the outbox bundle."""
    now = datetime.now(timezone.utc)
    rows = [
        # (bundleId, queue, priority, topic, sizeBytes, created_days_ago)
        ("b:sha256:evict-low-old", "inbox", "low", "knowledge", 0.5 * MB, 30),
        ("b:sha256:evict-normal", "inbox", "normal", "coordination", 0.5 * MB, 10),
        ("b:sha256:keep-emergency", "inbox", "emergency", "mutual-aid", 0.5 * MB, 20),
        ("b:sha256:keep-outbox", "outbox", "low", "inventory", 0.5 * MB, 40),
    ]
    conn = sqlite3.connect(db_path)
    try:
        for bundle_id, queue, priority, topic, size_bytes, days_ago in rows:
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
async def executor_db(tmp_path):
    """Temp bundles DB (2MB seeded) + the DB_PATH switch the services use."""
    db_path = str(tmp_path / "gap078.db")
    init_test_db(db_path)
    _seed_bundles(db_path)

    old_db_path = os.environ.get("DB_PATH")
    os.environ["DB_PATH"] = db_path

    import app.database.db as db_module

    db_module._db_connection = None

    yield db_path

    from app.database.db import close_db

    await close_db()
    db_module._db_connection = None

    if old_db_path:
        os.environ["DB_PATH"] = old_db_path
    elif "DB_PATH" in os.environ:
        del os.environ["DB_PATH"]

    Path(db_path).unlink(missing_ok=True)


def _db_bundle_ids(db_path: str) -> set:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("SELECT bundleId FROM bundles").fetchall()
    finally:
        conn.close()
    return {row[0] for row in rows}


def _approved(proposal_type: ProposalType, data: dict) -> Proposal:
    p = Proposal(
        agent_name="commons-router",
        proposal_type=proposal_type,
        title=f"test {proposal_type.value}",
        explanation="acceptance test proposal",
        inputs_used=["cache_metrics"],
        constraints=[],
        data=data,
        requires_approval=["system-admin"],
    )
    p.add_approval("system-admin", True)
    assert p.status == ProposalStatus.APPROVED
    return p


async def test_cache_eviction_actually_evicts_bundles(executor_db):
    """An approved CACHE_EVICTION must free real space from the bundles
    table and report a real evicted count / post-eviction size."""
    executor = ProposalExecutor()
    try:
        result = await executor.execute_proposal(
            _approved(
                ProposalType.CACHE_EVICTION,
                {
                    "target_free_mb": 1,
                    "overage_mb": 1,
                    "evict_criteria": ["low-priority bundles older than 30 days"],
                    "cache_state": {"used_mb": 2.0, "bundle_count": 4},
                },
            )
        )
    finally:
        await executor.close()

    assert result["cache_size_bytes_before"] == 2 * MB
    assert result["evicted_count"] == 2, (
        f"expected the 2 oldest evictable bundles to be deleted, got {result!r}"
    )
    assert result["cache_size_bytes_after"] == 1 * MB
    assert result["freed_bytes"] == 1 * MB

    remaining = _db_bundle_ids(executor_db)
    assert "b:sha256:evict-low-old" not in remaining, "old low-priority bundle was not evicted"
    assert "b:sha256:evict-normal" not in remaining, "old normal-priority bundle was not evicted"
    assert "b:sha256:keep-emergency" in remaining, "emergency bundle was evicted"
    assert "b:sha256:keep-outbox" in remaining, "outbox (unsent local) bundle was evicted"


async def test_cache_priority_produces_real_state_mutation(executor_db):
    """An approved CACHE_PRIORITY must persist the policy via CacheService
    (observable in the node DB), not just echo proposal.data."""
    adjustments = [
        "Boost perishables for rapid forwarding",
        "Boost coordination bundles for work party scheduling",
        "Maintain knowledge indexes for query responses",
    ]
    executor = ProposalExecutor()
    try:
        result = await executor.execute_proposal(
            _approved(
                ProposalType.CACHE_PRIORITY,
                {"role": "bridge", "adjustments": adjustments},
            )
        )
    finally:
        await executor.close()

    # The service's real result, not an echo: a stored confirmation
    assert result.get("stored") is True, f"no real storage confirmation in {result!r}"
    assert result["policy"]["role"] == "bridge"
    assert result["policy"]["adjustments"] == adjustments

    # Observable mutation in the node's cache DB
    conn = sqlite3.connect(executor_db)
    try:
        row = conn.execute(
            "SELECT value FROM metadata WHERE key = 'cache_priority_policy'"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None, "cache priority policy was not persisted to the cache DB"
    stored = json.loads(row[0])
    assert stored["role"] == "bridge"
    assert stored["adjustments"] == adjustments


async def test_forwarding_policy_applied_via_forwarding_service(executor_db):
    """An approved FORWARDING_POLICY must be applied through
    ForwardingService (persisted + readable), not just logged."""
    policy = {
        "aggressive_forward": ["emergency", "perishable", "coordination", "indexes"],
        "on_request": ["large_knowledge"],
        "opportunistic": ["low_priority", "historical_data"],
        "bandwidth_budget_mbps": 5.0,
    }
    executor = ProposalExecutor()
    try:
        result = await executor.execute_proposal(
            _approved(ProposalType.FORWARDING_POLICY, {"policy": policy})
        )
    finally:
        await executor.close()

    assert result.get("applied") is True, f"no real application confirmation in {result!r}"
    assert result["policy"] == policy

    # The policy is now stored on the node and readable back by the service
    from app.services.forwarding_service import ForwardingService

    stored = await ForwardingService().get_forwarding_policy()
    assert stored is not None, "forwarding policy was not persisted"
    assert stored["policy"] == policy
