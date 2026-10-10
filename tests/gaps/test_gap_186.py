"""
GAP-186 acceptance test: temporal justice check-in query and coordination
suggestions must be backed by real data, not `return []` stubs.

Root causes under test:
- app/services/temporal_justice_service.py: get_slow_exchanges_needing_check_in
  ended in "# This would need a custom query - for now return empty" /
  "return []", and get_coordination_suggestions ended in
  "# For now, return empty" / "return []".
- The repository had no query for either: last_contact_at was written by
  update_slow_exchange_status but never read.

Passes when:
(1) an exchange backdated to last_contact_at = now - 10 days is returned by
    get_slow_exchanges_needing_check_in(days_since_contact=7) while an
    exchange just moved to in_progress (fresh last_contact_at) is not;
(2) an exchange between two users who each have weekly availability
    windows (day_of_week 3 and 4) yields a non-empty list of dict
    suggestions from get_coordination_suggestions.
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
async def test_check_in_includes_backdated_exchange_not_fresh_one(service):
    svc, conn = service
    ex = await svc.create_slow_exchange("u1", "u2", "weaving", "crafts", 30)
    await conn.execute(
        "UPDATE slow_exchanges SET last_contact_at = ? WHERE id = ?",
        ((datetime.now(timezone.utc) - timedelta(days=10)).isoformat(), ex.id),
    )
    await conn.commit()

    fresh = await svc.create_slow_exchange("u2", "u1", "repair help", "labor", 30)
    await svc.update_slow_exchange(fresh.id, "in_progress")

    result = await svc.get_slow_exchanges_needing_check_in(days_since_contact=7)
    ids = [e.id for e in result]
    assert ex.id in ids, "backdated exchange must need a check-in"
    assert fresh.id not in ids, "just-contacted in_progress exchange must not"


@pytest.mark.asyncio
async def test_coordination_suggestions_nonempty_with_weekly_windows(service):
    svc, conn = service
    exchange = await svc.create_slow_exchange("u1", "u2", "weaving", "crafts", 30)

    for user in ("u1", "u2"):
        for day in (3, 4):
            await svc.add_availability_window(
                user,
                90,
                "weekly",
                day_of_week=day,
                start_time="09:00",
                end_time="11:00",
            )

    suggestions = await svc.get_coordination_suggestions(exchange.id)
    assert isinstance(suggestions, list) and len(suggestions) > 0, (
        "weekly overlapping windows must produce coordination suggestions"
    )
    for sug in suggestions:
        assert isinstance(sug, dict)
        assert sug["start"], "suggestion must have a concrete start"
        assert sug["end"], "suggestion must have a concrete end"
