"""
GAP-158 acceptance test: Temporal Justice Service must run real queries.

Root causes under test:
- TemporalJusticeService.get_slow_exchanges_needing_check_in() was a stub
  ending in "# This would need a custom query - for now return empty" /
  "return []".
- TemporalJusticeService.get_coordination_suggestions() was a stub ending
  in "# For now, return empty" / "return []".
- Neither method was exposed by any API route, so the temporal justice
  features were unreachable through the running app.

Passes when:
(1) a slow exchange whose last_contact_at is 10 days old is returned by
    get_slow_exchanges_needing_check_in(days_since_contact=7) and one
    contacted 1 day ago is not;
(2) a slow exchange between two users with overlapping weekly
    availability windows yields a non-empty list of coordination
    suggestions, each with start/end datetimes inside both parties'
    windows;
(3) both behaviours are reachable through the FastAPI app.
"""

import sqlite3
from datetime import datetime, timedelta, timezone

import aiosqlite
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from app.main import app
from app.database.temporal_justice_repository import TemporalJusticeRepository
from app.services.temporal_justice_service import TemporalJusticeService
from tests.conftest import init_test_db
from tests.gaps.helpers import seed_app_db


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


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


@pytest.mark.asyncio
async def test_check_in_returns_stale_exchange_not_recently_contacted(service):
    """A 10-day-quiet exchange needs a check-in; a 1-day-quiet one does not."""
    svc, conn = service
    stale = await svc.create_slow_exchange("u1", "u2", "weaving", "crafts", 30)
    recent = await svc.create_slow_exchange("u2", "u1", "seed saving", "food", 30)

    ten_days_ago = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    one_day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    await conn.execute(
        "UPDATE slow_exchanges SET last_contact_at = ? WHERE id = ?",
        (ten_days_ago, stale.id),
    )
    await conn.execute(
        "UPDATE slow_exchanges SET last_contact_at = ? WHERE id = ?",
        (one_day_ago, recent.id),
    )
    await conn.commit()

    result = await svc.get_slow_exchanges_needing_check_in(days_since_contact=7)
    ids = [e.id for e in result]
    assert stale.id in ids, "exchange quiet for 10 days must need a check-in"
    assert recent.id not in ids, "exchange contacted 1 day ago must not"


@pytest.mark.asyncio
async def test_coordination_suggestions_fall_inside_both_parties_windows(service):
    """Overlapping weekly windows must produce concrete, shared times."""
    svc, conn = service
    exchange = await svc.create_slow_exchange("u1", "u2", "weaving", "crafts", 30)

    for user in ("u1", "u2"):
        await svc.add_availability_window(
            user, 120, "weekly", day_of_week=3, start_time="10:00", end_time="12:00"
        )
        await svc.add_availability_window(
            user, 120, "weekly", day_of_week=4, start_time="14:00", end_time="16:00"
        )

    suggestions = await svc.get_coordination_suggestions(exchange.id)
    assert suggestions, "overlapping weekly windows must yield suggestions"

    u1_windows = await svc.get_user_availability("u1")
    u2_windows = await svc.get_user_availability("u2")
    for sug in suggestions:
        start = datetime.fromisoformat(sug["start"])
        end = datetime.fromisoformat(sug["end"])
        assert end > start, f"suggestion {sug} ends before it starts"
        for windows in (u1_windows, u2_windows):
            assert any(
                w.day_of_week == start.weekday()
                and w.start_time <= start.strftime("%H:%M")
                and end.strftime("%H:%M") <= w.end_time
                for w in windows
            ), f"suggestion {sug} is outside one party's availability windows"


def test_check_in_and_suggestions_reachable_through_api(tmp_path, monkeypatch):
    """Both queries must be exposed by the running app, not just the service."""
    db_path = str(tmp_path / "app.db")
    tokens = seed_app_db(db_path, members=("u1", "u2"))
    monkeypatch.setenv("DB_PATH", db_path)

    client = TestClient(app)
    csrf = _csrf(client)
    h1 = {**csrf, "Authorization": f"Bearer {tokens['u1']}"}
    h2 = {**csrf, "Authorization": f"Bearer {tokens['u2']}"}

    for headers in (h1, h2):
        for day in (3, 4):
            resp = client.post(
                "/api/temporal-justice/availability-windows",
                json={
                    "duration_minutes": 120,
                    "recurrence_type": "weekly",
                    "day_of_week": day,
                    "start_time": "10:00",
                    "end_time": "12:00",
                },
                headers=headers,
            )
            assert resp.status_code == 200, resp.text

    resp = client.post(
        "/api/temporal-justice/slow-exchanges",
        json={
            "offerer_id": "u1",
            "requester_id": "u2",
            "what": "weaving",
            "category": "crafts",
            "expected_duration_days": 30,
        },
        headers=h1,
    )
    assert resp.status_code == 200, resp.text
    exchange_id = resp.json()["id"]

    # Backdate last contact so the exchange now needs a check-in.
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE slow_exchanges SET last_contact_at = ? WHERE id = ?",
        (
            (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(),
            exchange_id,
        ),
    )
    conn.commit()
    conn.close()

    resp = client.get(
        "/api/temporal-justice/slow-exchanges/check-ins?days_since_contact=7",
        headers=h1,
    )
    assert resp.status_code == 200, resp.text
    assert [e["id"] for e in resp.json()] == [exchange_id]

    resp = client.get(
        f"/api/temporal-justice/slow-exchanges/{exchange_id}/coordination-suggestions",
        headers=h2,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json(), "API must return real coordination suggestions"
