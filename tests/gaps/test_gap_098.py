"""
GAP-098 acceptance test: Cache Manager Empty Return

SpeculativeCacheManager.get_cache_stats() must not swallow exceptions
and return {}. When the cache database is unavailable, the failure must
propagate so that GET /discovery/cache/stats (whose HTTP 500 handler
is otherwise dead code) and GET /discovery/stats surface the error
instead of silently reporting an empty cache.
"""

import pytest
import pytest_asyncio

from discovery_search.database import IndexCacheDB
from discovery_search.services import SpeculativeCacheManager


@pytest_asyncio.fixture
async def cache_manager(tmp_path, monkeypatch):
    import discovery_search.database.db as ddb

    monkeypatch.setattr(ddb, "DB_DIR", tmp_path)
    monkeypatch.setattr(ddb, "DB_PATH", tmp_path / "discovery_search.db")
    ddb._db_connection = None

    await ddb.init_discovery_db()

    yield SpeculativeCacheManager(max_cache_mb=1)

    await ddb.close_discovery_db()
    ddb._db_connection = None


@pytest.mark.parametrize(
    "error",
    [OSError("database unavailable"), RuntimeError("cache database corrupted")],
    ids=["OSError", "RuntimeError"],
)
async def test_get_cache_stats_propagates_db_error(
    cache_manager, monkeypatch, error
):
    def failing_stats():
        raise error

    monkeypatch.setattr(
        IndexCacheDB, "get_cache_stats", staticmethod(failing_stats)
    )

    with pytest.raises(type(error)):
        await cache_manager.get_cache_stats()
