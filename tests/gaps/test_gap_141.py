"""GAP-141 acceptance test: rapid response cell statistics must be computed
from the cell's REAL alerts, not from active-only rows.

Acceptance (from triage):
- temp SQLite DB with the rapid_alerts/alert_responders schema
- 3 alerts for cell 'cell-1' with created_at within the last 30 days:
  one status='active' (level critical) and two status='resolved'
  (levels urgent, watch, resolved ~30 min after created_at),
  plus 2 alert_responders rows for one resolved alert
- RapidResponseService(db_path).get_cell_statistics('cell-1', days=30)
  must return:
    total_alerts == 3
    by_level == {'critical': 1, 'urgent': 1, 'watch': 1}
    resolution_rate == 0.67
    avg_response_time_minutes > 0

Fails today: RapidResponseRepository.get_active_alerts filters
status='active', so resolved alerts never reach the service and the
statistics observe total_alerts == 1 and resolution_rate == 0.0.
"""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app.models.rapid_response import AlertLevel, AlertType, AlertStatus, ResponderStatus, ResponderRole
from app.services.rapid_response_service import RapidResponseService

CELL_ID = "cell-1"


def _utc(dt: datetime) -> str:
    return dt.isoformat()


def _insert_alert(conn, alert_id, level, status, created, resolved=None, cell_id=CELL_ID):
    conn.execute(
        """
        INSERT INTO rapid_alerts (
            id, alert_type, alert_level, status, reported_by, cell_id,
            location_hint, description, created_at, updated_at, expires_at,
            resolved_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            alert_id,
            AlertType.ICE_RAID.value,
            level.value,
            status.value,
            "u1",
            cell_id,
            "7th & Main, downtown",
            "test alert",
            _utc(created),
            _utc(created),
            _utc(created + timedelta(hours=24)),
            _utc(resolved) if resolved else None,
        ),
    )


def _insert_responder(conn, responder_id, alert_id, user_id, responded):
    conn.execute(
        """
        INSERT INTO alert_responders (
            id, alert_id, user_id, status, role, responded_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            responder_id,
            alert_id,
            user_id,
            ResponderStatus.RESPONDING.value,
            ResponderRole.LEGAL.value,
            _utc(responded),
        ),
    )


@pytest.fixture()
def stats_db(tmp_path):
    """Temp DB with the rapid_alerts schema and the triage's exact scenario."""
    db_path = str(tmp_path / "rapid.db")
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE users (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT UNIQUE,
            created_at TEXT NOT NULL,
            last_login TEXT,
            settings TEXT DEFAULT '{}'
        );
        CREATE TABLE rapid_alerts (
            id TEXT PRIMARY KEY,
            alert_type TEXT NOT NULL,
            alert_level TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            reported_by TEXT NOT NULL,
            cell_id TEXT NOT NULL,
            location_hint TEXT NOT NULL,
            coordinates TEXT,
            description TEXT NOT NULL,
            people_affected INTEGER,
            coordinator_id TEXT,
            coordinator_claimed_at TEXT,
            resolved_at TEXT,
            resolution_notes TEXT,
            confirmed INTEGER DEFAULT 0,
            confirmed_by TEXT,
            confirmed_at TEXT,
            auto_downgrade_at TEXT,
            bundle_id TEXT,
            propagation_radius_km REAL DEFAULT 50.0,
            purge_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE alert_responders (
            id TEXT PRIMARY KEY,
            alert_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            status TEXT NOT NULL,
            role TEXT NOT NULL,
            eta_minutes INTEGER,
            notes TEXT,
            responded_at TEXT NOT NULL,
            arrived_at TEXT,
            departed_at TEXT,
            UNIQUE(alert_id, user_id)
        );
        """
    )

    now = datetime.now(timezone.utc)
    # active critical alert, 2 hours old (inside the 1-day window too)
    _insert_alert(conn, "alert-active", AlertLevel.CRITICAL, AlertStatus.ACTIVE, now - timedelta(hours=2))
    # resolved urgent alert, 2 days old, resolved 30 min after creation
    _insert_alert(conn, "alert-res-1", AlertLevel.URGENT, AlertStatus.RESOLVED,
                  now - timedelta(days=2), now - timedelta(days=2) + timedelta(minutes=30))
    # resolved watch alert, 3 days old, resolved 30 min after creation
    _insert_alert(conn, "alert-res-2", AlertLevel.WATCH, AlertStatus.RESOLVED,
                  now - timedelta(days=3), now - timedelta(days=3) + timedelta(minutes=30))
    # 60-day-old resolved alert: outside the 30-day window, must be excluded
    _insert_alert(conn, "alert-old", AlertLevel.WATCH, AlertStatus.RESOLVED,
                  now - timedelta(days=60), now - timedelta(days=60) + timedelta(minutes=30))
    # two responders on one resolved alert
    _insert_responder(conn, "resp-1", "alert-res-1", "u2", now - timedelta(days=2) + timedelta(minutes=5))
    _insert_responder(conn, "resp-2", "alert-res-1", "u3", now - timedelta(days=2) + timedelta(minutes=10))
    conn.commit()
    conn.close()
    return db_path


def test_cell_statistics_count_all_alerts_in_window(stats_db):
    service = RapidResponseService(stats_db)
    stats = service.get_cell_statistics(CELL_ID, days=30)

    assert stats["total_alerts"] == 3, (
        f"expected the 3 in-window alerts (any status), got {stats['total_alerts']}: {stats}"
    )
    assert stats["by_level"] == {"critical": 1, "urgent": 1, "watch": 1}, stats["by_level"]


def test_cell_statistics_resolution_rate_is_real(stats_db):
    service = RapidResponseService(stats_db)
    stats = service.get_cell_statistics(CELL_ID, days=30)

    # 2 of the 3 in-window alerts are resolved
    assert stats["resolution_rate"] == 0.67, (
        f"expected 2/3 == 0.67, got {stats['resolution_rate']}"
    )


def test_cell_statistics_avg_response_time_is_real(stats_db):
    service = RapidResponseService(stats_db)
    stats = service.get_cell_statistics(CELL_ID, days=30)

    # both resolved alerts were resolved ~30 minutes after creation
    assert stats["avg_response_time_minutes"] > 0, (
        f"expected a positive average response time, got {stats}"
    )
    assert stats["avg_response_time_minutes"] == 30, (
        f"expected 30 (created_at -> resolved_at), got {stats['avg_response_time_minutes']}"
    )


def test_cell_statistics_counts_responders(stats_db):
    service = RapidResponseService(stats_db)
    stats = service.get_cell_statistics(CELL_ID, days=30)

    # 2 responders on the one alert that had responders
    assert stats["avg_responders"] == 2, f"expected 2, got {stats['avg_responders']}"


def test_cell_statistics_respects_days_window(stats_db):
    service = RapidResponseService(stats_db)

    stats_30 = service.get_cell_statistics(CELL_ID, days=30)
    assert stats_30["total_alerts"] == 3

    # With a 1-day window only the 1-day-old active alert is in range
    stats_1 = service.get_cell_statistics(CELL_ID, days=1)
    assert stats_1["total_alerts"] == 1, f"days window ignored: {stats_1}"
    assert stats_1["by_level"] == {"critical": 1, "urgent": 0, "watch": 0}, stats_1["by_level"]


def test_cell_statistics_empty_cell_is_honestly_zero(stats_db):
    service = RapidResponseService(stats_db)
    stats = service.get_cell_statistics("cell-that-does-not-exist", days=30)

    assert stats == {
        "total_alerts": 0,
        "by_level": {"critical": 0, "urgent": 0, "watch": 0},
        "avg_response_time_minutes": 0,
        "avg_responders": 0,
        "resolution_rate": 0.0,
    }, stats
