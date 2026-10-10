"""
GAP-159 acceptance test: the two Saturnalia placeholders work together.

GAP-159 is the umbrella for the two placeholder methods confirmed still open
at triage time: _activate_role_swap_mode (a bare `pass`) and
check_scheduled_events (an unconditional `return []`). The individual gaps
(129/137/138) proved each behaviour in isolation - manual role swap, and
scheduling of a network-wide config. This test closes the umbrella by
exercising the combination neither of those covered: a SCHEDULED
(cell-scoped) event that must both fire from the scheduler AND perform a real
steward inversion in the cell.

It drives the public service interface on a temp database:
- an enabled quarterly, cell-scoped config with ROLE_SWAP enabled,
- next_scheduled_start rewritten to the past,
- check_scheduled_events() triggers it (SCHEDULED, ACTIVE),
- the triggered event activates role swaps for the cell (steward role
  inverted in cell_memberships),
- the config is rescheduled into the future,
- completing the event restores the steward role and marks swaps RESTORED.
"""

import sqlite3
from datetime import datetime, timedelta, UTC

import pytest

from app.models.saturnalia import (
    EventStatus,
    SaturnaliaMode,
    SwapStatus,
    TriggerType,
)
from app.services.saturnalia_service import SaturnaliaService

from tests.gaps.helpers import seed_app_db

CELL_ID = "cell-1"
STEWARDS = ("s1",)
MEMBERS = ("m1",)


@pytest.fixture
def service(tmp_path):
    db_path = str(tmp_path / "app.db")
    seed_app_db(db_path, cell_id=CELL_ID, members=STEWARDS + MEMBERS)
    # s1 is the cell steward; m1 is a trusted member (carries a vouch).
    from app.database.vouch_repository import VouchRepository
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE cell_memberships SET role = 'steward' "
        "WHERE cell_id = ? AND user_id = ?",
        (CELL_ID, STEWARDS[0]),
    )
    conn.commit()
    conn.close()
    VouchRepository(db_path).create_vouch(STEWARDS[0], MEMBERS[0], "cell-introduction")
    return SaturnaliaService(db_path)


def _steward_role(db_path: str, user_id: str) -> str:
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT role FROM cell_memberships "
        "WHERE cell_id = ? AND user_id = ? AND is_active = 1",
        (CELL_ID, user_id),
    ).fetchone()
    conn.close()
    return row[0] if row else None


def test_scheduled_cell_event_performs_real_role_swap(tmp_path, service):
    # The service fixture is built on tmp_path; re-derive the db path for the
    # membership assertions.
    db_path = str(tmp_path / "app.db")

    config = service.create_config(
        created_by=STEWARDS[0],
        enabled_modes=[SaturnaliaMode.ROLE_SWAP],
        frequency="quarterly",
        duration_hours=24,
        cell_id=CELL_ID,
    )
    # Force the schedule past due so the scheduler must fire it.
    config.next_scheduled_start = datetime.now(UTC) - timedelta(hours=1)
    service.repo.update_config(config)

    events = service.check_scheduled_events()

    # Scheduling half: exactly this config fired, as a SCHEDULED ACTIVE event.
    assert len(events) == 1
    event = events[0]
    assert event.config_id == config.id
    assert event.trigger_type == TriggerType.SCHEDULED
    assert event.status == EventStatus.ACTIVE

    # Role-swap half: the scheduled event inverted the cell's steward role.
    swaps = service.get_active_swaps_for_event(event.id)
    assert len(swaps) >= 1
    for swap in swaps:
        assert swap.status == SwapStatus.ACTIVE
        assert swap.original_role == "steward"
        assert swap.original_user_id == STEWARDS[0]
        assert swap.temporary_user_id != swap.original_user_id
        assert swap.scope_type == "cell"
        assert swap.scope_id == CELL_ID

    # The real membership row changed: steward demoted, member promoted.
    assert _steward_role(db_path, STEWARDS[0]) != "steward"
    assert _steward_role(db_path, MEMBERS[0]) == "steward"

    # The config was rescheduled into the future.
    config_after = service.get_config(config.id)
    assert config_after.next_scheduled_start is not None
    assert config_after.next_scheduled_start > datetime.now(UTC)

    # Completing restores the original roles and marks swaps RESTORED.
    service.complete_event(event.id)
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT status, restored_at FROM saturnalia_role_swaps WHERE event_id = ?",
        (event.id,),
    ).fetchall()
    conn.close()
    assert len(rows) == len(swaps)
    for status, restored_at in rows:
        assert status == SwapStatus.RESTORED.value
        assert restored_at is not None
    assert _steward_role(db_path, STEWARDS[0]) == "steward"
    assert _steward_role(db_path, MEMBERS[0]) != "steward"
