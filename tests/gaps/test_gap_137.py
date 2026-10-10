"""
GAP-137 acceptance test: automatic role swap must pick trusted members and
respect ROLE_SWAP opt-outs.

The E2E test that claimed coverage (tests/e2e/test_saturnalia_e2e.py::
test_role_swap_during_event) only calls service.create_role_swap() by hand and
never asserts that trigger_event produces swaps automatically. This test
drives trigger_event alone (no manual create_role_swap) and checks the real
selection rules:

- the temporary steward is a non-steward member of the cell who has a trust
  record (an active vouch in the web of trust),
- members who recorded a ROLE_SWAP opt-out are never selected,
- completing the event marks every swap RESTORED with a restoration timestamp.
"""

import sqlite3

import pytest

from app.auth.steward_auth import verify_steward
from app.database.vouch_repository import VouchRepository
from app.models.saturnalia import (
    EventStatus,
    SaturnaliaMode,
    SwapStatus,
)
from app.services.saturnalia_service import SaturnaliaService

from tests.gaps.helpers import seed_app_db

CELL_ID = "cell-1"
STEWARDS = ("s1",)
MEMBERS = ("m1",)


def _seed_cell(db_path: str):
    seed_app_db(db_path, cell_id=CELL_ID, members=STEWARDS + MEMBERS)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE cell_memberships SET role = 'steward' "
        "WHERE cell_id = ? AND user_id = ?",
        (CELL_ID, STEWARDS[0]),
    )
    conn.commit()
    conn.close()


def _vouch_for(db_path: str, vouchee: str):
    """Give the member a trust record: the steward vouches for them."""
    vouch_repo = VouchRepository(db_path)
    vouch_repo.create_vouch(STEWARDS[0], vouchee, "cell-introduction")


@pytest.mark.asyncio
async def test_trigger_event_swaps_steward_with_trusted_member(tmp_path, monkeypatch):
    db_path = str(tmp_path / "app.db")
    _seed_cell(db_path)
    _vouch_for(db_path, MEMBERS[0])
    monkeypatch.setenv("DB_PATH", db_path)

    service = SaturnaliaService(db_path)
    config = service.create_config(
        created_by=STEWARDS[0],
        enabled_modes=[SaturnaliaMode.ROLE_SWAP],
        frequency="manual",
        duration_hours=24,
        cell_id=CELL_ID,
    )

    # No manual create_role_swap: trigger_event must do the swapping.
    event = service.trigger_event(config.id, triggered_by=STEWARDS[0], manual=True)

    swaps = service.get_active_swaps_for_event(event.id)
    assert len(swaps) >= 1
    for swap in swaps:
        assert swap.status == SwapStatus.ACTIVE
        assert swap.original_user_id == STEWARDS[0]
        assert swap.temporary_user_id == MEMBERS[0]
        assert swap.scope_type == "cell"
        assert swap.scope_id == CELL_ID

    # The trusted member now passes the real steward check; the steward does not.
    assert await verify_steward(MEMBERS[0], CELL_ID) is True
    assert await verify_steward(STEWARDS[0], CELL_ID) is False

    # Completing the event restores every swap with a timestamp.
    completed = service.complete_event(event.id)
    assert completed.status == EventStatus.COMPLETED
    all_swaps = service.get_swaps_for_event(event.id)
    assert len(all_swaps) == len(swaps)
    for swap in all_swaps:
        assert swap.status == SwapStatus.RESTORED
        assert swap.restored_at is not None
    assert await verify_steward(STEWARDS[0], CELL_ID) is True
    assert await verify_steward(MEMBERS[0], CELL_ID) is False


@pytest.mark.asyncio
async def test_member_without_trust_record_is_not_selected(tmp_path, monkeypatch):
    db_path = str(tmp_path / "app.db")
    _seed_cell(db_path)
    # No vouch anywhere: m1 has no trust record.
    monkeypatch.setenv("DB_PATH", db_path)

    service = SaturnaliaService(db_path)
    config = service.create_config(
        created_by=STEWARDS[0],
        enabled_modes=[SaturnaliaMode.ROLE_SWAP],
        frequency="manual",
        duration_hours=24,
        cell_id=CELL_ID,
    )
    event = service.trigger_event(config.id, triggered_by=STEWARDS[0], manual=True)

    # No trusted candidate exists, so no swap is made and the steward keeps
    # the role rather than handing it to an unknown member.
    swaps = service.get_active_swaps_for_event(event.id)
    assert len(swaps) == 0
    assert await verify_steward(STEWARDS[0], CELL_ID) is True
    assert await verify_steward(MEMBERS[0], CELL_ID) is False


@pytest.mark.asyncio
async def test_opted_out_member_is_not_selected(tmp_path, monkeypatch):
    db_path = str(tmp_path / "app.db")
    _seed_cell(db_path)
    _vouch_for(db_path, MEMBERS[0])
    monkeypatch.setenv("DB_PATH", db_path)

    service = SaturnaliaService(db_path)
    # The trusted member opts out of role swaps for this cell.
    service.create_opt_out(
        user_id=MEMBERS[0],
        mode=SaturnaliaMode.ROLE_SWAP,
        scope_type="cell",
        scope_id=CELL_ID,
        reason="Need a stable role right now",
        is_permanent=True,
    )
    assert service.is_user_opted_out(MEMBERS[0], SaturnaliaMode.ROLE_SWAP, scope_id=CELL_ID) is True

    config = service.create_config(
        created_by=STEWARDS[0],
        enabled_modes=[SaturnaliaMode.ROLE_SWAP],
        frequency="manual",
        duration_hours=24,
        cell_id=CELL_ID,
    )
    event = service.trigger_event(config.id, triggered_by=STEWARDS[0], manual=True)

    # The opted-out member is the only candidate; they must not be selected.
    swaps = service.get_active_swaps_for_event(event.id)
    assert len(swaps) == 0
    assert await verify_steward(STEWARDS[0], CELL_ID) is True
    assert await verify_steward(MEMBERS[0], CELL_ID) is False
