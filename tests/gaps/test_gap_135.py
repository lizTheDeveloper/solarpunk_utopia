"""GAP-135: Panic Service 'All Clear' Never Sent.

Acceptance:
1. unit - PanicService with a real BundleService: resolve_burn_notice
   must leave a signed trust:BurnNoticeResolved bundle in the OUTBOX
   queue and report that all-clear propagated.
2. DI - the service from app.api.panic.get_panic_service() must have a
   bundle service, and POST /api/panic/burn-notice/resolve on an
   existing notice must leave a trust:BurnNoticeResolved bundle in the
   outbox; when propagation is unavailable the endpoint must NOT claim
   "all clear sent to network".
"""
import os

import pytest
from datetime import datetime as _dt
from app.auth.models import User as _User
from fastapi.testclient import TestClient

from app.api.panic import get_panic_service
from app.database import QueueManager
from app.models.panic import BurnNoticeStatus
from app.models.queue import QueueName
from app.services.bundle_service import BundleService
from app.services.crypto_service import CryptoService
from app.services.panic_service import PanicService
from tests.conftest import init_test_db


@pytest.fixture
def dtn_env(tmp_path, monkeypatch):
    """Temp DTN queue database + temp panic DB."""
    import app.database.db as db_module

    queue_db = str(tmp_path / "dtn_bundles.db")
    init_test_db(queue_db)
    monkeypatch.setenv("DB_PATH", queue_db)
    db_module._db_connection = None

    monkeypatch.setenv("PANIC_DB_PATH", str(tmp_path / "solarpunk.db"))
    os.makedirs("data", exist_ok=True)  # keys dir for pre-fix code paths

    yield tmp_path


def _csrf_headers(client: TestClient) -> dict:
    """Obtain a CSRF token via the app's own endpoint (double-submit cookie)."""
    r = client.post("/auth/csrf-token")
    assert r.status_code == 200, r.text
    return {"X-CSRF-Token": r.json()["csrf_token"]}


async def test_resolve_propagates_real_all_clear_bundle(dtn_env):
    """resolve_burn_notice must enqueue a signed all-clear bundle and say so."""
    service = PanicService(
        db_path=str(dtn_env / "panic.db"),
        bundle_service=BundleService(CryptoService(keys_dir=dtn_env / "keys")),
    )

    notice = await service.create_burn_notice("u1", "manual_trigger")

    resolved, all_clear_propagated = await service.resolve_burn_notice("u1", notice.id)
    assert resolved is True
    assert all_clear_propagated is True, (
        "_propagate_all_clear must report success when it enqueued the bundle"
    )

    bundles = await QueueManager.list_queue(QueueName.OUTBOX)
    matching = [
        b for b in bundles
        if b.payloadType == "trust:BurnNoticeResolved"
        and b.payload.get("notice_id") == notice.id
    ]
    assert matching, "expected trust:BurnNoticeResolved bundle in OUTBOX"
    assert matching[0].signature, "all-clear bundle must be signed"

    stored = service.repo.get_burn_notice(notice.id)
    assert stored.status == BurnNoticeStatus.RESOLVED
    assert stored.resolved_at is not None


async def test_api_dependency_has_bundle_service(dtn_env):
    """The service the API constructs must actually have a DTN path."""
    service = get_panic_service()
    assert service.bundle_service is not None


async def test_resolve_endpoint_sends_real_all_clear_bundle(dtn_env):
    """POST /api/panic/burn-notice/resolve leaves a real bundle in the outbox."""
    from app.auth.middleware import get_current_user
    from app.main import app as fastapi_app

    fastapi_app.dependency_overrides[get_current_user] = lambda: _User(id="u-api", name="u-api", created_at=_dt.now())
    try:
        client = TestClient(fastapi_app)
        headers = _csrf_headers(client)

        created = client.post("/api/panic/burn-notice", json={"reason": "manual_trigger"}, headers=headers)
        assert created.status_code == 200, created.text
        notice_id = created.json()["notice"]["id"]

        resolved = client.post(
            "/api/panic/burn-notice/resolve", json={"notice_id": notice_id}, headers=headers
        )
        assert resolved.status_code == 200, resolved.text
        assert "all clear sent to network" in resolved.json()["message"]

        bundles = await QueueManager.list_queue(QueueName.OUTBOX)
        matching = [
            b for b in bundles
            if b.payloadType == "trust:BurnNoticeResolved"
            and b.payload.get("notice_id") == notice_id
        ]
        assert matching, "resolve endpoint must enqueue the all-clear bundle"
        assert matching[0].signature
    finally:
        fastapi_app.dependency_overrides.clear()


async def test_resolve_endpoint_does_not_claim_all_clear_when_unavailable(dtn_env):
    """Without a DTN path the endpoint must not lie about the all clear."""
    from app.api import panic as panic_api
    from app.auth.middleware import get_current_user
    from app.main import app as fastapi_app

    unwired = PanicService(db_path=str(dtn_env / "unwired.db"))
    fastapi_app.dependency_overrides[get_current_user] = lambda: _User(id="u-api2", name="u-api2", created_at=_dt.now())
    fastapi_app.dependency_overrides[panic_api.get_panic_service] = lambda: unwired
    try:
        client = TestClient(fastapi_app)
        headers = _csrf_headers(client)

        created = client.post("/api/panic/burn-notice", json={"reason": "manual_trigger"}, headers=headers)
        assert created.status_code == 200, created.text
        notice_id = created.json()["notice"]["id"]

        resolved = client.post(
            "/api/panic/burn-notice/resolve", json={"notice_id": notice_id}, headers=headers
        )
        assert resolved.status_code == 200, resolved.text
        message = resolved.json()["message"].lower()
        assert "all clear sent" not in message, (
            f"endpoint claimed the all clear was sent but no DTN path existed: {message}"
        )
        assert "not sent" in message

        bundles = await QueueManager.list_queue(QueueName.OUTBOX)
        assert not [
            b for b in bundles if b.payloadType == "trust:BurnNoticeResolved"
        ]

        # The notice itself must still be resolved
        assert unwired.repo.get_burn_notice(notice_id).status == BurnNoticeStatus.RESOLVED
    finally:
        fastapi_app.dependency_overrides.clear()
