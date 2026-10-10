"""GAP-127: Rapid Response Alert Propagation Not Implemented.

create_alert produces a signed EMERGENCY-priority bundle, but it is left in
the OUTBOX queue and nothing in the product code ever transitions it to the
PENDING queue that /sync/pull (ForwardingService.get_bundles_for_forwarding)
reads. The only OUTBOX->PENDING transition was the manual
POST /bundles/{id}/to-pending endpoint, which no worker or startup task
calls. So the alert bundle sat in outbox forever and was never returned to
the bridge node sync worker — created but never propagated.

Acceptance (from triage): create a CRITICAL alert via the real service on a
temp DB, then WITHOUT any manual to-pending call or QueueManager.move,
invoke ForwardingService().get_bundles_for_forwarding() (the exact source
used by GET /sync/pull) and assert some returned bundle has
payload["alert_id"] == alert.id and priority == Priority.EMERGENCY.
"""
import os
import tempfile
from pathlib import Path

import pytest
import pytest_asyncio

from app.models.priority import Priority
from app.models.rapid_response import AlertLevel, AlertType
from app.services.bundle_service import BundleService
from app.services.crypto_service import CryptoService
from app.services.forwarding_service import ForwardingService
from app.services.rapid_response_service import RapidResponseService
from tests.conftest import init_test_db


@pytest.fixture
def crypto():
    temp_dir = Path(tempfile.mkdtemp())
    yield CryptoService(keys_dir=temp_dir)
    import shutil
    shutil.rmtree(temp_dir, ignore_errors=True)


@pytest_asyncio.fixture
async def service(crypto):
    temp_dir = Path(tempfile.mkdtemp())
    db_path = str(temp_dir / "gap127.db")
    init_test_db(db_path)

    old_db_path = os.environ.get("DB_PATH")
    os.environ["DB_PATH"] = db_path

    import app.database.db as db_module
    db_module._db_connection = None

    yield RapidResponseService(db_path, BundleService(crypto))

    from app.database.db import close_db
    await close_db()
    db_module._db_connection = None

    if old_db_path:
        os.environ["DB_PATH"] = old_db_path
    elif "DB_PATH" in os.environ:
        del os.environ["DB_PATH"]

    Path(db_path).unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_critical_alert_bundle_reachable_by_sync_pull_without_manual_move(service):
    """The bridge node sync worker (GET /sync/pull) must see the alert bundle
    with no manual OUTBOX->PENDING move anywhere."""
    alert = await service.create_alert(
        user_id="user-alice",
        cell_id="cell-downtown",
        alert_type=AlertType.ICE_RAID,
        alert_level=AlertLevel.CRITICAL,
        location_hint="7th & Main",
        description="ICE vans spotted",
        user_trust_score=0.85,
    )

    assert alert.bundle_id is not None
    assert alert.bundle_id.startswith("b:sha256:")

    # This is the exact call GET /sync/pull makes (app/api/sync.py:210)
    # to feed the mesh bridge node sync worker.
    bundles = await ForwardingService().get_bundles_for_forwarding()

    alert_bundles = [b for b in bundles if b.payload.get("alert_id") == alert.id]
    assert alert_bundles, (
        f"alert bundle {alert.bundle_id!r} was not returned by "
        "get_bundles_for_forwarding: it never left the outbox queue, so "
        "the sync worker can never propagate it"
    )
    assert all(b.priority == Priority.EMERGENCY for b in alert_bundles)


@pytest.mark.asyncio
async def test_urgent_alert_bundle_also_reachable_by_sync_pull(service):
    """Non-critical alerts (PERISHABLE priority) must propagate too."""
    alert = await service.create_alert(
        user_id="user-bob",
        cell_id="cell-downtown",
        alert_type=AlertType.CHECKPOINT,
        alert_level=AlertLevel.URGENT,
        location_hint="highway 60",
        description="checkpoint spotted",
        user_trust_score=0.6,
    )

    bundles = await ForwardingService().get_bundles_for_forwarding()

    alert_bundles = [b for b in bundles if b.payload.get("alert_id") == alert.id]
    assert alert_bundles, (
        f"urgent alert bundle {alert.bundle_id!r} was not returned by "
        "get_bundles_for_forwarding"
    )
    assert all(b.priority == Priority.PERISHABLE for b in alert_bundles)


def test_outbox_drain_terminates_when_a_bundle_cannot_move(monkeypatch):
    """A bundle that fails to move must not hang the sync worker."""
    import asyncio
    from app.services.forwarding_service import ForwardingService
    from app.database import queues

    stuck = type("B", (), {"bundleId": "b:stuck"})()
    calls = []
    async def list_queue(q, limit=500):
        calls.append(q)
        if len(calls) > 50:
            raise AssertionError("outbox drain is looping forever on an unmovable bundle")
        return [stuck]
    async def move(bid, a, b):
        return False
    monkeypatch.setattr(queues.QueueManager, "list_queue", staticmethod(list_queue))
    monkeypatch.setattr(queues.QueueManager, "move", staticmethod(move))

    svc = ForwardingService.__new__(ForwardingService)
    moved = asyncio.run(svc._drain_outbox_to_pending())
    assert moved == 0
