"""
GAP-190 acceptance test: slow exchange check-in must be a real query over
slow_exchanges.last_contact_at, not an unconditional `return []`.

Root cause under test:
- TemporalJusticeService.get_slow_exchanges_needing_check_in ended in
  "# This would need a custom query - for now return empty" / "return []".
- The repository never queried last_contact_at even though the column
  exists (migration 012) and is refreshed by update_slow_exchange_status.

Passes when, against a real migrated SQLite database:
(1) an exchange with last_contact_at 10 days ago is returned by
    get_slow_exchanges_needing_check_in(days_since_contact=7), while one
    with last_contact_at 1 day ago and one that is 'completed' with
    last_contact_at 10 days ago are not;
(2) an exchange whose last_contact_at is NULL (never contacted) is
    returned.
"""

from datetime import datetime, timedelta, timezone

import aiosqlite
import pytest
import pytest_asyncio

from app.database.temporal_justice_repository import TemporalJusticeRepository
from app.services.temporal_justice_service import TemporalJusticeService
from tests.conftest import init_test_db


@pytest_asyncio.fixture
async def service(tmp_path):
    """TemporalJusticeService over a fully-migrated temp database."""
    db_path = str(tmp_path / "temporal.db")
    init_test_db(db_path)
    conn = await aiosqlite.connect(db_path)
    conn.row_factory = aiosqlite.Row
    now = datetime.now(timezone.utc).isoformat()
    for uid in ("u1", "u2"):
        await conn.execute(
            "INSERT INTO users (id, name, created_at) VALUES (?, ?, ?)",
            (uid, uid, now),
        )
    await conn.commit()
    yield TemporalJusticeService(TemporalJusticeRepository(conn)), conn
    await conn.close()


@pytest.mark.asyncio
async def test_check_in_returns_stale_not_fresh_or_completed(service):
    svc, conn = service
    ten_days_ago = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    one_day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()

    stale = await svc.create_slow_exchange("u1", "u2", "weaving", "crafts", 30)
    fresh = await svc.create_slow_exchange("u2", "u1", "compost", "gardening", 30)
    done = await svc.create_slow_exchange("u1", "u2", "mending", "textiles", 30)
    await svc.update_slow_exchange(done.id, "completed")

    await conn.execute(
        "UPDATE slow_exchanges SET last_contact_at = ? WHERE id = ?",
        (ten_days_ago, stale.id),
    )
    await conn.execute(
        "UPDATE slow_exchanges SET last_contact_at = ? WHERE id = ?",
        (one_day_ago, fresh.id),
    )
    await conn.execute(
        "UPDATE slow_exchanges SET last_contact_at = ? WHERE id = ?",
        (ten_days_ago, done.id),
    )
    await conn.commit()

    result = await svc.get_slow_exchanges_needing_check_in(days_since_contact=7)
    ids = [e.id for e in result]
    assert stale.id in ids, "stale coordinating exchange must need a check-in"
    assert fresh.id not in ids, "recently contacted exchange must not"
    assert done.id not in ids, "completed exchange must not"


@pytest.mark.asyncio
async def test_check_in_returns_never_contacted_exchange(service):
    svc, conn = service
    never = await svc.create_slow_exchange("u1", "u2", "storytelling", "education", 60)
    assert never.last_contact_at is None

    result = await svc.get_slow_exchanges_needing_check_in(days_since_contact=7)
    ids = [e.id for e in result]
    assert never.id in ids, "never-contacted exchange must need a check-in"
