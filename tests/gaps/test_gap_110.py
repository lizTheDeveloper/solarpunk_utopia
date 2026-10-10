"""GAP-110: Rapid Response Bundle Propagation Never Actually Happens.

add_update and add_media stored placeholder bundle IDs
('bundle-update-*' / 'bundle-media-*') that exist in no queue, so
escalations, de-escalations, ALL CLEAR broadcasts, and encrypted media
documentation were never propagated over the DTN mesh.

Acceptance (from triage):
(a) After service.add_update(alert_id, user, 'status_change', 'msg'),
    update.bundle_id starts with 'b:sha256:' (not 'bundle-update-') AND
    bundle_service.get_bundle(update.bundle_id) returns a real Bundle
    whose payload contains the update message and alert_id.
(b) After service.add_media(alert_id, user, 'photo', 'encrypted...', 123),
    media.storage_bundle_id starts with 'b:sha256:' AND the bundle is
    retrievable with payloadType indicating rapid:Media and the
    encrypted data in the payload.

Both fail today because the stored IDs are placeholders that exist in
no queue (get_bundle returns None).
"""
import os
import tempfile
from pathlib import Path

import pytest
import pytest_asyncio

from app.models.rapid_response import AlertLevel, AlertType
from app.services.bundle_service import BundleService
from app.services.crypto_service import CryptoService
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
    """RapidResponseService backed by a real BundleService on a temp DB."""
    temp_dir = Path(tempfile.mkdtemp())
    db_path = str(temp_dir / "gap110.db")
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


async def _create_critical_alert(service: RapidResponseService):
    return await service.create_alert(
        user_id="user-alice",
        cell_id="cell-downtown",
        alert_type=AlertType.ICE_RAID,
        alert_level=AlertLevel.CRITICAL,
        location_hint="7th & Main",
        description="ICE vans spotted",
        user_trust_score=0.85,
    )


@pytest.mark.asyncio
async def test_add_update_creates_real_propagatable_bundle(service):
    alert = await _create_critical_alert(service)

    message = "Agents entering building, legal observers on scene"
    update = await service.add_update(
        alert_id=alert.id,
        posted_by="user-bob",
        update_type="status_change",
        message=message,
    )

    assert update.bundle_id is not None
    assert update.bundle_id.startswith("b:sha256:"), (
        f"update.bundle_id is a placeholder, not a content-addressed bundle id: {update.bundle_id!r}"
    )

    # The bundle must actually exist in the DTN queue system
    bundle = await service.bundle_service.get_bundle(update.bundle_id)
    assert bundle is not None, (
        f"bundle {update.bundle_id!r} does not exist in any queue (placeholder id)"
    )
    assert bundle.payload["alert_id"] == alert.id
    assert bundle.payload["message"] == message
    assert bundle.payload["update_id"] == update.id

    # The persisted update record must carry the same real bundle id
    timeline = service.get_alert_timeline(alert.id)
    saved = next(u for u in timeline if u.id == update.id)
    assert saved.bundle_id == update.bundle_id
    assert saved.bundle_id.startswith("b:sha256:")


@pytest.mark.asyncio
async def test_add_update_escalation_carries_new_level_in_bundle(service):
    """An escalation update bundle must carry the new alert level."""
    alert = await service.create_alert(
        user_id="user-alice",
        cell_id="cell-downtown",
        alert_type=AlertType.CHECKPOINT,
        alert_level=AlertLevel.URGENT,
        location_hint="highway 60",
        description="checkpoint spotted",
        user_trust_score=0.6,
    )

    update = await service.add_update(
        alert_id=alert.id,
        posted_by="user-bob",
        update_type="escalation",
        message="Situation worsening, more agents arriving",
        new_alert_level=AlertLevel.CRITICAL,
    )

    bundle = await service.bundle_service.get_bundle(update.bundle_id)
    assert bundle is not None
    assert bundle.payload["new_alert_level"] == "critical"


@pytest.mark.asyncio
async def test_add_media_creates_real_propagatable_bundle(service):
    alert = await _create_critical_alert(service)

    encrypted_data = "enc:v1:base64data:abcd1234"
    media = await service.add_media(
        alert_id=alert.id,
        captured_by="user-carol",
        media_type="photo",
        encrypted_data=encrypted_data,
        file_size_bytes=123,
    )

    assert media.storage_bundle_id is not None
    assert media.storage_bundle_id.startswith("b:sha256:"), (
        f"media.storage_bundle_id is a placeholder, not a content-addressed bundle id: {media.storage_bundle_id!r}"
    )

    # The bundle must actually exist in the DTN queue system
    bundle = await service.bundle_service.get_bundle(media.storage_bundle_id)
    assert bundle is not None, (
        f"bundle {media.storage_bundle_id!r} does not exist in any queue (placeholder id)"
    )
    assert bundle.payloadType == "rapid:Media"
    assert bundle.payload["alert_id"] == alert.id
    assert bundle.payload["media_id"] == media.id
    assert bundle.payload["media_type"] == "photo"
    assert bundle.payload["encrypted_data"] == encrypted_data
    assert bundle.payload["file_size_bytes"] == 123

    # The persisted media record must carry the same real bundle id
    stored = service.get_alert_media(alert.id)
    assert len(stored) == 1
    assert stored[0].storage_bundle_id == media.storage_bundle_id
    assert stored[0].storage_bundle_id.startswith("b:sha256:")
