"""GAP-164: Forwarding: hop count never incremented/persisted; peer_trust_score from query string.

Root cause: GET /sync/pull and POST /sync/request handed bundles to peers
without ever incrementing or persisting hopCount, so is_hop_limit_exceeded()
could never trigger. Both endpoints also took peer_trust_score and
peer_is_local from the CALLER's query string, so any anonymous caller could
claim trust 1.0 and extract TRUSTED-audience bundles.

Fix under test: peers authenticate with a node Ed25519 signature
(X-Peer-* headers verified against the local node's peer registry), trust
and locality come from the local registry record, and serving a bundle to
a peer increments + persists hopCount.

Acceptance (from triage):
1. A bundle pushed via node A and pulled from B is stored with hopCount 1.
2. A bundle at its hop limit is not returned by /sync/pull.
3. ?peer_trust_score=1.0 from an unknown peer gets no TRUSTED bundles.

Driven through the public HTTP interface (TestClient) with one temp
database per node; the DB_PATH env var selects which node's database the
process-wide connection pool talks to.
"""
import asyncio
import hashlib
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.database.db as db_module
from app.database.db import init_db, close_db
from app.models.bundle import BundleCreate
from app.models.priority import Audience, Priority, Topic
from app.services.crypto_service import CryptoService

PASSWORD = "correct horse battery staple"


def _init_node_db(db_path: str) -> None:
    """Run the product's own init_db() against a temp database path."""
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


def _db_rows(db_path: str) -> dict:
    """bundleId -> (hopCount, queue) straight from the node's SQLite file."""
    conn = sqlite3.connect(db_path)
    try:
        return {
            row[0]: (row[1], row[2])
            for row in conn.execute("SELECT bundleId, hopCount, queue FROM bundles")
        }
    finally:
        conn.close()


def peer_headers(crypto: CryptoService, method: str, target: str,
                 peer_id: str, body: bytes = b"") -> dict:
    """Build the X-Peer-* signature headers for one request.

    Signed payload: "{METHOD} {target} {timestamp} {nonce} {sha256(body)}"
    where target is the request path plus the query string exactly as sent.
    """
    timestamp = datetime.now(timezone.utc).isoformat()
    nonce = secrets.token_hex(16)
    payload = (
        f"{method.upper()} {target} {timestamp} {nonce} "
        f"{hashlib.sha256(body).hexdigest()}"
    )
    return {
        "X-Peer-Id": peer_id,
        "X-Peer-Signature": crypto.sign(payload),
        "X-Peer-Nonce": nonce,
        "X-Peer-Timestamp": timestamp,
    }


def make_target(url: str) -> str:
    """Same target string the server signs over: path + ?query as sent."""
    return url


@pytest.fixture
def mesh(tmp_path):
    """Two nodes (A, B), each with its own temp database and node keypair,
    plus spare keypairs for peer identities C, D and an unknown peer X."""
    env = SimpleNamespace()
    env.a_db = str(tmp_path / "node_a.db")
    env.b_db = str(tmp_path / "node_b.db")
    _init_node_db(env.a_db)
    _init_node_db(env.b_db)

    env.crypto_a = CryptoService(keys_dir=tmp_path / "keys_a")
    env.crypto_b = CryptoService(keys_dir=tmp_path / "keys_b")
    env.crypto_c = CryptoService(keys_dir=tmp_path / "keys_c")
    env.crypto_d = CryptoService(keys_dir=tmp_path / "keys_d")
    env.crypto_x = CryptoService(keys_dir=tmp_path / "keys_x")

    from app.api.sync import router as sync_router
    from app.api.auth import router as auth_router
    from app.api.bundles import router as bundles_router

    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(bundles_router)
    app.include_router(sync_router)
    env.client = TestClient(app)

    def use(node_db: str) -> None:
        os.environ["DB_PATH"] = node_db
        db_module._db_connection = None

    env.use = use
    yield env

    db_module._db_connection = None
    os.environ.pop("DB_PATH", None)


def _operator_headers(env: SimpleNamespace, node_db: str, name: str = "operator") -> dict:
    env.use(node_db)
    r = env.client.post(
        "/auth/register", json={"name": name, "password": PASSWORD}
    )
    if r.status_code == 409:
        r = env.client.post(
            "/auth/login", json={"name": name, "password": PASSWORD}
        )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _register_peer(env: SimpleNamespace, node_db: str, operator: dict,
                   peer_id: str, crypto: CryptoService,
                   trust: float = 0.9, is_local: bool = True) -> None:
    env.use(node_db)
    r = env.client.post(
        "/sync/peers",
        json={
            "peer_id": peer_id,
            "public_key": crypto.get_public_key_pem(),
            "trust_score": trust,
            "is_local": is_local,
        },
        headers=operator,
    )
    assert r.status_code == 200, r.text


def _create_bundle_on_a(env: SimpleNamespace, operator: dict, **overrides) -> dict:
    """Create a real signed bundle on node A via POST /bundles."""
    env.use(env.a_db)
    fields = dict(
        payload={"message": "gap164 bundle"},
        payloadType="test:GAP164",
        priority=Priority.NORMAL,
        audience=Audience.PUBLIC,
        topic=Topic.COORDINATION,
        tags=["gap164"],
        hopLimit=5,
        ttl_hours=24,
    )
    fields.update(overrides)
    r = env.client.post("/bundles", json=fields, headers=operator)
    assert r.status_code in (200, 201), r.text
    return r.json()


def _push_bundles_to_b(env: SimpleNamespace, bundles: list) -> dict:
    """Node A pushes bundles to node B via POST /sync/push."""
    env.use(env.b_db)
    body = json.dumps(bundles).encode("utf-8")
    r = env.client.post(
        "/sync/push",
        content=body,
        headers={
            "Content-Type": "application/json",
            **peer_headers(env.crypto_a, "POST", "/sync/push", "node-a", body),
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def _pull_from_b(env: SimpleNamespace, crypto: CryptoService, peer_id: str,
                 query: str = "") -> "TestClient.__bound_method__":
    """Peer pulls from node B via GET /sync/pull (+ optional query string)."""
    env.use(env.b_db)
    target = f"/sync/pull{query}"
    return env.client.get(
        target,
        headers=peer_headers(crypto, "GET", target, peer_id),
    )


def test_pushed_via_a_pulled_from_b_stored_with_hop_count_1(mesh):
    """Acceptance 1: bundle pushed via A and pulled from B -> stored hopCount 1."""
    op_a = _operator_headers(mesh, mesh.a_db, "op-a")
    op_b = _operator_headers(mesh, mesh.b_db, "op-b")
    _register_peer(mesh, mesh.b_db, op_b, "node-a", mesh.crypto_a, trust=0.9)
    _register_peer(mesh, mesh.b_db, op_b, "node-c", mesh.crypto_c, trust=0.9)

    bundle = _create_bundle_on_a(mesh, op_a)
    bundle_id = bundle["bundleId"]
    assert bundle["hopCount"] == 0

    # A pushes the bundle to B: B stores it as received (hopCount 0)
    push = _push_bundles_to_b(mesh, [bundle])
    assert push["accepted"] == 1, push
    assert _db_rows(mesh.b_db)[bundle_id] == (0, "inbox")

    # C pulls the bundle from B: B serves it over the wire and must
    # increment + persist the hop count to 1
    r = _pull_from_b(mesh, mesh.crypto_c, "node-c", "?max_bundles=100")
    assert r.status_code == 200, r.text
    served = [b for b in r.json()["bundles"] if b["bundleId"] == bundle_id]
    assert served, f"bundle {bundle_id} not returned by /sync/pull: {r.text}"
    assert served[0]["hopCount"] == 1, (
        f"pulled bundle must carry hopCount 1, got {served[0]['hopCount']}"
    )
    assert _db_rows(mesh.b_db)[bundle_id][0] == 1, (
        "hopCount must be persisted in B's database after the pull"
    )


def test_bundle_at_hop_limit_not_returned_by_pull(mesh):
    """Acceptance 2: a bundle at its hop limit is not returned by /sync/pull."""
    op_a = _operator_headers(mesh, mesh.a_db, "op-a")
    op_b = _operator_headers(mesh, mesh.b_db, "op-b")
    _register_peer(mesh, mesh.b_db, op_b, "node-a", mesh.crypto_a, trust=0.9)
    _register_peer(mesh, mesh.b_db, op_b, "node-c", mesh.crypto_c, trust=0.9)

    bundle = _create_bundle_on_a(mesh, op_a, hopLimit=1)
    bundle_id = bundle["bundleId"]
    _push_bundles_to_b(mesh, [bundle])

    # First pull: hopCount 0 < hopLimit 1 -> returned, B persists hopCount 1
    r1 = _pull_from_b(mesh, mesh.crypto_c, "node-c", "?max_bundles=100")
    assert r1.status_code == 200, r1.text
    assert any(b["bundleId"] == bundle_id for b in r1.json()["bundles"])
    assert _db_rows(mesh.b_db)[bundle_id][0] == 1

    # Second pull: hopCount 1 >= hopLimit 1 -> must NOT be returned
    r2 = _pull_from_b(mesh, mesh.crypto_c, "node-c", "?max_bundles=100")
    assert r2.status_code == 200, r2.text
    assert not any(b["bundleId"] == bundle_id for b in r2.json()["bundles"]), (
        "bundle at its hop limit must not be returned by /sync/pull"
    )


def test_trusted_audience_uses_local_registry_not_query_param(mesh):
    """Acceptance 3: trust comes from the local registry, not the query string."""
    op_a = _operator_headers(mesh, mesh.a_db, "op-a")
    op_b = _operator_headers(mesh, mesh.b_db, "op-b")
    _register_peer(mesh, mesh.b_db, op_b, "node-a", mesh.crypto_a, trust=0.9)
    _register_peer(mesh, mesh.b_db, op_b, "node-c", mesh.crypto_c, trust=0.3)
    _register_peer(mesh, mesh.b_db, op_b, "node-d", mesh.crypto_d, trust=0.9)

    trusted = _create_bundle_on_a(mesh, op_a, audience=Audience.TRUSTED)
    public = _create_bundle_on_a(mesh, op_a)
    _push_bundles_to_b(mesh, [trusted, public])

    # Low-trust peer (registry trust 0.3): PUBLIC yes, TRUSTED no
    r1 = _pull_from_b(mesh, mesh.crypto_c, "node-c", "?max_bundles=100")
    assert r1.status_code == 200, r1.text
    ids = {b["bundleId"] for b in r1.json()["bundles"]}
    assert public["bundleId"] in ids
    assert trusted["bundleId"] not in ids, (
        "TRUSTED bundle must not be served to a peer whose registry trust is 0.3"
    )

    # Claiming trust 1.0 via the old query parameter changes nothing
    r2 = _pull_from_b(mesh, mesh.crypto_c, "node-c",
                      "?max_bundles=100&peer_trust_score=1.0")
    assert r2.status_code == 200, r2.text
    ids2 = {b["bundleId"] for b in r2.json()["bundles"]}
    assert trusted["bundleId"] not in ids2, (
        "?peer_trust_score=1.0 must not grant access to TRUSTED bundles"
    )

    # High-trust peer (registry trust 0.9) does get the TRUSTED bundle
    r3 = _pull_from_b(mesh, mesh.crypto_d, "node-d", "?max_bundles=100")
    assert r3.status_code == 200, r3.text
    ids3 = {b["bundleId"] for b in r3.json()["bundles"]}
    assert trusted["bundleId"] in ids3, (
        "peer with registry trust 0.9 must receive TRUSTED bundles"
    )

    # Unknown peer (not in the local registry): refused outright, so it
    # certainly gets no TRUSTED bundles even with ?peer_trust_score=1.0
    env = mesh
    env.use(env.b_db)
    target = "/sync/pull?max_bundles=100&peer_trust_score=1.0"
    r4 = env.client.get(
        target,
        headers=peer_headers(env.crypto_x, "GET", target, "node-x"),
    )
    assert r4.status_code in (401, 403), (
        f"unknown peer must be refused, got {r4.status_code}"
    )
