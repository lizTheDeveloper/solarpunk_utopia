"""GAP-177: Bundles API Missing Auth Integration.

All 9 /bundles endpoints had zero authentication. Any unauthenticated
caller could POST /bundles, and BundleService would sign it with the
node's own private key — minting network-valid bundles under this node's
identity. The bridge node sync worker uses /sync/*, so the /bundles
router has no node-to-node consumers that depend on being open.

Acceptance (from triage): unauthenticated requests must be rejected
(401/403) on all 9 endpoints and must not mutate state; the same
requests with a valid Bearer session token (created via /auth/register)
must succeed, and a created bundle must appear in the outbox.

The test mounts the real routers (app.api.bundles, app.api.auth) on a
minimal FastAPI app with a temp database — the routers are exactly the
code the production app includes (app/main.py:271).
"""
import asyncio
import os
import sqlite3
import tempfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

VALID_BUNDLE = {
    "payload": {"message": "gap177 acceptance"},
    "payloadType": "test:GAP177",
    "priority": "normal",
    "audience": "public",
    "topic": "coordination",
    "tags": ["gap177"],
    "hopLimit": 10,
}


def _init_temp_db(db_path: str) -> None:
    """Run the product's own init_db() against a temp database path."""
    import app.database.db as db_module
    from app.database.db import init_db, close_db

    old_const = db_module.DB_PATH
    old_env = os.environ.get("DB_PATH")
    db_module.DB_PATH = Path(db_path)
    os.environ["DB_PATH"] = db_path
    db_module._db_connection = None
    try:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(init_db())
            loop.run_until_complete(close_db())
        finally:
            loop.close()
    finally:
        db_module.DB_PATH = old_const
        if old_env:
            os.environ["DB_PATH"] = old_env
        elif "DB_PATH" in os.environ:
            del os.environ["DB_PATH"]


def _outbox_count(db_path: str) -> int:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM bundles WHERE queue = 'outbox'"
        ).fetchone()
        return row[0]
    finally:
        conn.close()


@pytest.fixture
def client(tmp_path):
    db_path = str(tmp_path / "gap177.db")
    _init_temp_db(db_path)

    import app.database.db as db_module
    # Point the global get_db() at the temp db for the test duration
    # (conftest's autouse fixture cleared DB_PATH before this fixture).
    os.environ["DB_PATH"] = db_path
    db_module._db_connection = None

    from app.api.bundles import router as bundles_router
    from app.api.auth import router as auth_router

    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(bundles_router)

    yield TestClient(app)

    db_module._db_connection = None
    if os.environ.get("DB_PATH") == db_path:
        del os.environ["DB_PATH"]


def _register_token(client: TestClient) -> str:
    r = client.post("/auth/register", json={"name": "Gap177User", "password": "correct horse battery staple"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def test_unauthenticated_create_bundle_rejected_and_no_state_change(client):
    before = _outbox_count(os.environ["DB_PATH"])

    r = client.post("/bundles", json=VALID_BUNDLE)

    assert r.status_code in (401, 403), (
        f"unauthenticated POST /bundles must be rejected, got {r.status_code}"
    )
    assert _outbox_count(os.environ["DB_PATH"]) == before, (
        "unauthenticated POST /bundles must not enqueue a bundle signed "
        "with the node key"
    )


def test_unauthenticated_read_endpoints_rejected(client):
    bundle_id = "b:sha256:deadbeef"
    for method, url in [
        ("get", "/bundles"),
        ("get", f"/bundles/{bundle_id}"),
        ("get", "/bundles/stats/queues"),
        ("get", "/bundles/stats/forwarding"),
    ]:
        r = getattr(client, method)(url)
        assert r.status_code in (401, 403), (
            f"unauthenticated {method.upper()} {url} must be rejected, "
            f"got {r.status_code}"
        )


def test_unauthenticated_mutating_endpoints_rejected(client):
    # Create a real bundle first (authenticated) so the mutating
    # endpoints below receive an existing bundle id / valid body.
    token = _register_token(client)
    headers = {"Authorization": f"Bearer {token}"}

    created = client.post("/bundles", json=VALID_BUNDLE, headers=headers)
    assert created.status_code in (200, 201), created.text
    bundle = created.json()
    bundle_id = bundle["bundleId"]

    for method, url in [
        ("post", f"/bundles/{bundle_id}/forward"),
        ("post", f"/bundles/{bundle_id}/to-pending"),
        ("post", f"/bundles/{bundle_id}/mark-delivered"),
    ]:
        r = getattr(client, method)(url)
        assert r.status_code in (401, 403), (
            f"unauthenticated {method.upper()} {url} must be rejected, "
            f"got {r.status_code}"
        )

    r = client.post("/bundles/receive", json=bundle)
    assert r.status_code in (401, 403), (
        f"unauthenticated POST /bundles/receive must be rejected, "
        f"got {r.status_code}"
    )


def test_authenticated_create_bundle_succeeds_and_lands_in_outbox(client):
    token = _register_token(client)
    headers = {"Authorization": f"Bearer {token}"}
    before = _outbox_count(os.environ["DB_PATH"])

    r = client.post("/bundles", json=VALID_BUNDLE, headers=headers)

    assert r.status_code in (200, 201), r.text
    bundle_id = r.json()["bundleId"]
    assert bundle_id.startswith("b:sha256:")
    assert _outbox_count(os.environ["DB_PATH"]) == before + 1

    listed = client.get("/bundles?queue=outbox", headers=headers)
    assert listed.status_code == 200, listed.text
    assert any(b["bundleId"] == bundle_id for b in listed.json())
