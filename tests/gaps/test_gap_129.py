"""
GAP-129 acceptance test: Saturnalia role swap must be real, not a placeholder.

The placeholder at app/services/saturnalia_service.py::_activate_role_swap_mode
was a bare `pass`: triggering a ROLE_SWAP event created no swaps, touched no
permissions, and completing the event restored nothing.

This test drives the public service interface against a temp database seeded
with a cell whose two users pass the real steward check
(app.auth.steward_auth.verify_steward, i.e. the cell_memberships role query):

- trigger_event with ROLE_SWAP creates active swaps where the temporary user
  is a different user than the original steward,
- the steward check passes for the temporary user and FAILS for the original
  steward while the event is active,
- complete_event restores the steward check for the original steward, fails
  it for the temporary user, and marks the swaps RESTORED.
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
STEWARDS = ("u1", "u2")
MEMBERS = ("u3", "u4", "u5", "u6")


@pytest.mark.asyncio
async def test_role_swap_triggers_real_steward_inversion(tmp_path, monkeypatch):
    db_path = str(tmp_path / "app.db")
    seed_app_db(db_path, cell_id=CELL_ID, members=STEWARDS + MEMBERS)

    # Two of the seeded users are stewards of the cell.
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE cell_memberships SET role = 'steward' "
        "WHERE cell_id = ? AND user_id IN (?, ?)",
        (CELL_ID, *STEWARDS),
    )
    conn.commit()
    conn.close()

    # Members carry trust records (a vouch) so they are eligible to receive
    # a steward role during the swap.
    vouch_repo = VouchRepository(db_path)
    for member_id in MEMBERS:
        vouch_repo.create_vouch("u1", member_id, "cell-introduction")

    # The steward check must run against THIS temp database.
    monkeypatch.setenv("DB_PATH", db_path)

    # Both seeded stewards pass the real steward check before the event.
    for user_id in STEWARDS:
        assert await verify_steward(user_id, CELL_ID) is True
    # Seeded members do not.
    for user_id in MEMBERS:
        assert await verify_steward(user_id, CELL_ID) is False

    service = SaturnaliaService(db_path)
    config = service.create_config(
        created_by="u1",
        enabled_modes=[SaturnaliaMode.ROLE_SWAP],
        frequency="manual",
        duration_hours=24,
        cell_id=CELL_ID,
    )

    event = service.trigger_event(config.id, triggered_by="u1", manual=True)

    # Role swap mode activated: swaps exist and swap different users.
    swaps = service.get_active_swaps_for_event(event.id)
    assert len(swaps) >= 1
    for swap in swaps:
        assert swap.temporary_user_id != swap.original_user_id
        assert swap.original_role == "steward"
        assert swap.scope_type == "cell"
        assert swap.scope_id == CELL_ID

    # While the event is active the steward check passes for the temporary
    # steward and fails for the demoted original steward.
    for swap in swaps:
        assert await verify_steward(swap.temporary_user_id, CELL_ID) is True
        assert await verify_steward(swap.original_user_id, CELL_ID) is False

    # Completing the event restores the original roles and marks swaps RESTORED.
    completed = service.complete_event(event.id)
    assert completed is not None
    assert completed.status == EventStatus.COMPLETED

    all_swaps = service.get_swaps_for_event(event.id)
    assert len(all_swaps) == len(swaps)
    for swap in all_swaps:
        assert swap.status == SwapStatus.RESTORED
        assert swap.restored_at is not None
        assert await verify_steward(swap.original_user_id, CELL_ID) is True
        assert await verify_steward(swap.temporary_user_id, CELL_ID) is False
