"""GAP-113: Panic Service Burn Notice Not Propagated.

Acceptance: obtain the service exactly as the API does (call
get_panic_service() from app/api/panic.py), create a burn notice, and
assert a SIGNED DTN bundle with payloadType 'trust:BurnNotice' exists in
the OUTBOX queue.

Fails on the old code because get_panic_service() constructed
PanicService without a BundleService, so propagate_burn_notice took the
silent fallback that flipped the local DB row to SENT and enqueued
nothing.
"""
import os

import pytest

from app.api.panic import get_panic_service
from app.database import QueueManager
from app.models.panic import BurnNoticeStatus
from app.models.queue import QueueName
from app.services.panic_service import PanicService
from tests.conftest import init_test_db


@pytest.fixture
def dtn_env(tmp_path, monkeypatch):
    """Temp DTN queue database + temp panic DB for the API dependency."""
    import app.database.db as db_module

    queue_db = str(tmp_path / "dtn_bundles.db")
    init_test_db(queue_db)
    monkeypatch.setenv("DB_PATH", queue_db)
    db_module._db_connection = None

    # The pre-fix get_panic_service() hardcodes data/solarpunk.db, which
    # needs the data directory to exist; the fixed version honours
    # PANIC_DB_PATH and uses the temp file below.
    os.makedirs("data", exist_ok=True)
    monkeypatch.setenv("PANIC_DB_PATH", str(tmp_path / "solarpunk.db"))

    yield tmp_path


async def test_api_service_propagates_signed_burn_notice_bundle(dtn_env):
    """The service the API actually uses must enqueue a real signed bundle."""
    service = get_panic_service()
    assert service.bundle_service is not None, (
        "get_panic_service must inject a real BundleService; a panic "
        "service without one cannot notify the network"
    )

    notice = await service.create_burn_notice("u1", "manual_trigger")

    bundles = await QueueManager.list_queue(QueueName.OUTBOX)
    matching = [
        b for b in bundles
        if b.payloadType == "trust:BurnNotice" and b.payload.get("user_id") == "u1"
    ]
    assert matching, "expected a trust:BurnNotice bundle in the OUTBOX queue"
    assert matching[0].signature, "burn notice bundle must be signed"
    assert matching[0].payload.get("notice_id") == notice.id

    # The persisted status must reflect a real send
    stored = service.repo.get_burn_notice(notice.id)
    assert stored.status == BurnNoticeStatus.SENT
    assert stored.propagated_at is not None


async def test_unwired_service_does_not_fake_sent(dtn_env):
    """Without a DTN path the notice must stay PENDING, never fake SENT."""
    db_path = str(dtn_env / "unwired.db")
    service = PanicService(db_path=db_path)  # no bundle service

    notice = await service.create_burn_notice("u2", "manual_trigger")

    stored = service.repo.get_burn_notice(notice.id)
    assert stored.status == BurnNoticeStatus.PENDING, (
        "a service without a BundleService must not mark the notice SENT"
    )
    assert stored.propagated_at is None

    bundles = await QueueManager.list_queue(QueueName.OUTBOX)
    assert not [b for b in bundles if b.payload.get("user_id") == "u2"]
