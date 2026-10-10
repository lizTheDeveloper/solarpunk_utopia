"""
GAP-138 acceptance test: check_scheduled_events must trigger past-due configs.

The method was a dead stub that unconditionally returned [], so configs with
a past-due next_scheduled_start never fired automatically (only manual
POST trigger worked) and nothing ever invoked the method.

This test drives the public service interface against a temp database with
three enabled configs:

1. quarterly with next_scheduled_start rewritten to now - 1 hour (past due),
2. manual (next_scheduled_start is None),
3. quarterly with a future next_scheduled_start.

check_scheduled_events() must return exactly one event - the past-due
config's, with trigger_type SCHEDULED and status ACTIVE - and afterwards the
past-due config's next_scheduled_start must be recomputed into the future,
while the manual and future configs must produce no events.
"""

from datetime import datetime, timedelta, UTC

import pytest

from app.models.saturnalia import EventStatus, SaturnaliaMode, TriggerType
from app.services.saturnalia_service import SaturnaliaService

from tests.conftest import init_test_db


@pytest.fixture
def service(tmp_path):
    db_path = str(tmp_path / "app.db")
    init_test_db(db_path)
    return SaturnaliaService(db_path)


def test_check_scheduled_events_triggers_only_past_due_configs(service):
    # Config 1: quarterly and past due.
    overdue = service.create_config(
        created_by="u1",
        enabled_modes=[SaturnaliaMode.ROLE_SWAP],
        frequency="quarterly",
        duration_hours=24,
    )
    overdue.next_scheduled_start = datetime.now(UTC) - timedelta(hours=1)
    service.repo.update_config(overdue)

    # Config 2: manual - no automatic scheduling at all.
    manual = service.create_config(
        created_by="u1",
        enabled_modes=[SaturnaliaMode.ROLE_SWAP],
        frequency="manual",
        duration_hours=24,
    )
    assert service.get_config(manual.id).next_scheduled_start is None

    # Config 3: quarterly with a future start (as created).
    future = service.create_config(
        created_by="u1",
        enabled_modes=[SaturnaliaMode.ROLE_SWAP],
        frequency="quarterly",
        duration_hours=24,
    )
    assert service.get_config(future.id).next_scheduled_start > datetime.now(UTC)

    events = service.check_scheduled_events()

    # Exactly the past-due config fires.
    assert len(events) == 1
    event = events[0]
    assert event.config_id == overdue.id
    assert event.trigger_type == TriggerType.SCHEDULED
    assert event.status == EventStatus.ACTIVE

    # The past-due config was rescheduled into the future.
    overdue_after = service.get_config(overdue.id)
    assert overdue_after.next_scheduled_start is not None
    assert overdue_after.next_scheduled_start > datetime.now(UTC)

    # The manual and future configs were left alone.
    assert service.get_config(manual.id).next_scheduled_start is None
    assert service.get_config(future.id).next_scheduled_start > datetime.now(UTC)


def test_check_scheduled_events_does_not_stack_active_events(service):
    # A config whose event is still active must not be triggered again by
    # the next scheduler pass, even if its next start is past due again
    # (e.g. a long event duration overlapping the next scheduled slot).
    config = service.create_config(
        created_by="u1",
        enabled_modes=[SaturnaliaMode.ROLE_SWAP],
        frequency="quarterly",
        duration_hours=24,
    )
    config.next_scheduled_start = datetime.now(UTC) - timedelta(hours=1)
    service.repo.update_config(config)

    first = service.check_scheduled_events()
    assert len(first) == 1

    # Force the next start past due again while the event is still active.
    active = service.get_config(config.id)
    active.next_scheduled_start = datetime.now(UTC) - timedelta(hours=1)
    service.repo.update_config(active)
    assert service.get_active_events()  # the event is still active

    second = service.check_scheduled_events()
    assert len(second) == 0

    # After the event completes, a past-due start fires again.
    service.complete_event(first[0].id)
    active = service.get_config(config.id)
    active.next_scheduled_start = datetime.now(UTC) - timedelta(hours=1)
    service.repo.update_config(active)
    third = service.check_scheduled_events()
    assert len(third) == 1
    assert third[0].config_id == config.id
