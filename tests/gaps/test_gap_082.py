"""
GAP-082 acceptance test: Discovery Search LRU Eviction Not Implemented

The speculative index cache must enforce its byte budget. When the cache
is full of FRESH (unexpired) indexes, adding one more index must evict
least-recently-accessed entries until the budget is met — not just delete
already-expired rows (of which there may be zero).
"""

import json
from datetime import datetime, timedelta, timezone

import pytest_asyncio

from discovery_search.database import IndexCacheDB
from discovery_search.services import SpeculativeCacheManager

# Each synthetic index payload is ~400 KB so that 3 indexes exceed the
# 1 MB budget while 2 fit under it.
ENTRY_PAD = 400_000


def _make_inventory_payload(node_id: str) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "index_type": "inventory",
        "node_id": node_id,
        "node_public_key": f"pubkey-{node_id}",
        "entries": [
            {
                "listing_id": f"listing-{node_id}",
                "listing_type": "offer",
                "resource_spec_id": "spec-tomato",
                "resource_name": "Tomatoes",
                "category": "food",
                "quantity": 10,
                "unit": "kg",
                "agent_id": f"agent-{node_id}",
                "description": "x" * ENTRY_PAD,
            }
        ],
        "generated_at": (now - timedelta(hours=1)).isoformat(),
        "expires_at": (now + timedelta(days=30)).isoformat(),
        "version": 1,
        "total_offers": 1,
        "total_needs": 0,
        "categories": ["food"],
    }


@pytest_asyncio.fixture
async def cache_manager(tmp_path, monkeypatch):
    """SpeculativeCacheManager backed by a temp discovery database."""
    import discovery_search.database.db as ddb

    monkeypatch.setattr(ddb, "DB_DIR", tmp_path)
    monkeypatch.setattr(ddb, "DB_PATH", tmp_path / "discovery_search.db")
    ddb._db_connection = None

    await ddb.init_discovery_db()

    manager = SpeculativeCacheManager(max_cache_mb=1)

    yield manager

    await ddb.close_discovery_db()
    ddb._db_connection = None


async def test_lru_eviction_enforces_budget_when_cache_full_of_fresh_indexes(
    cache_manager,
):
    from discovery_search.models import IndexType

    # Seed three FRESH indexes (expires far in the future) directly at the
    # database layer; together they exceed the 1 MB budget.
    seeded = {}
    for node_id in ("node-a", "node-b", "node-c"):
        payload = _make_inventory_payload(node_id)
        seeded[node_id] = payload
        await IndexCacheDB.store_index(
            index_type=IndexType.INVENTORY,
            node_id=node_id,
            node_public_key=payload["node_public_key"],
            bundle_id=f"bundle:{node_id}",
            index_data=payload,
            generated_at=datetime.fromisoformat(payload["generated_at"]),
            expires_at=datetime.fromisoformat(payload["expires_at"]),
            entry_count=1,
            size_bytes=len(json.dumps(payload).encode("utf-8")),
        )

    stats = await IndexCacheDB.get_cache_stats()
    # Precondition: cache is full of fresh indexes and over budget.
    assert stats["total_bytes"] > cache_manager.max_cache_bytes
    assert "inventory" in stats["by_type"]
    assert stats["by_type"]["inventory"]["count"] == 3

    # Access node-a and node-b so node-c is strictly the
    # least-recently-accessed entry.
    assert (
        await cache_manager.get_cached_index("node-a", IndexType.INVENTORY)
        is not None
    )
    assert (
        await cache_manager.get_cached_index("node-b", IndexType.INVENTORY)
        is not None
    )

    # Caching one more fresh index must evict LRU entries until the
    # budget is met.
    payload_d = _make_inventory_payload("node-d")
    assert await cache_manager.cache_index_bundle("bundle:node-d", payload_d) is True

    stats = await IndexCacheDB.get_cache_stats()
    assert stats["total_bytes"] <= cache_manager.max_cache_bytes, (
        f"cache over budget after eviction: {stats['total_bytes']} "
        f"> {cache_manager.max_cache_bytes}"
    )

    manager_stats = await cache_manager.get_cache_stats()
    assert manager_stats["is_over_budget"] is False

    # The strictly least-recently-accessed entry (node-c) must be the one
    # evicted first.
    assert (
        await cache_manager.get_cached_index("node-c", IndexType.INVENTORY)
        is None
    )
    # The new index was actually stored.
    assert (
        await cache_manager.get_cached_index("node-d", IndexType.INVENTORY)
        is not None
    )
