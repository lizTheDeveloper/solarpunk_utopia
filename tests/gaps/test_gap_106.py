"""
GAP-106: adding a genesis node (trust 1.0) requires a real multi-signature quorum.

Threat model:
- one genesis node acting alone must not be able to add genesis nodes;
- in particular it must not be able to mint fresh keypairs and "sign as"
  other genesis members (the request-supplied-key forgery);
- signatures must bind the new node's id AND signing key (no replay/substitution);
- a small network (fewer genesis nodes than the threshold) must not be bricked.
"""

import base64
from datetime import datetime, UTC

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app.main import app
from app.auth.middleware import get_current_user
from app.auth.models import User
from app.database.vouch_repository import VouchRepository
from app.services.web_of_trust_service import genesis_add_payload

NEW_USER = "genesis-newbie"


def _pem(k: Ed25519PrivateKey) -> str:
    return k.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()


def _sig(signer_id, key, user_id, new_key_pem):
    raw = key.sign(genesis_add_payload(user_id, new_key_pem).encode())
    return {"signer_id": signer_id, "signature": base64.b64encode(raw).decode()}


def _env(tmp_path, monkeypatch, n_genesis):
    db = str(tmp_path / "vouch.db")
    monkeypatch.setenv("DATABASE_PATH", db)
    repo = VouchRepository(db)
    keys = {}
    for i in range(1, n_genesis + 1):
        gid = f"genesis-{i}"
        keys[gid] = Ed25519PrivateKey.generate()
        repo.add_genesis_node(gid, added_by="bootstrap", signing_public_key=_pem(keys[gid]))
    app.dependency_overrides[get_current_user] = lambda: User(id="genesis-1", name="genesis-1", created_at=datetime.now(UTC))
    client = TestClient(app)
    csrf = {"X-CSRF-Token": client.post("/auth/csrf-token").json()["csrf_token"]}
    return client, repo, keys, csrf


@pytest.fixture
def env(tmp_path, monkeypatch):
    yield _env(tmp_path, monkeypatch, 4)
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def small_env(tmp_path, monkeypatch):
    yield _env(tmp_path, monkeypatch, 2)
    app.dependency_overrides.pop(get_current_user, None)


def _add(client, csrf, body, user=NEW_USER):
    return client.post(f"/vouch/genesis/add/{user}", json=body, headers=csrf)


def test_no_cosignatures_is_refused(env):
    client, repo, keys, csrf = env
    new = Ed25519PrivateKey.generate()
    r = _add(client, csrf, {"signing_public_key": _pem(new), "signatures": []})
    assert r.status_code == 403
    assert NEW_USER not in repo.get_genesis_nodes()


def test_forged_signatures_with_minted_keys_are_refused(env):
    """The facade attack: one node mints keys and signs as three genesis members."""
    client, repo, keys, csrf = env
    new = _pem(Ed25519PrivateKey.generate())
    forged = [_sig(f"genesis-{i}", Ed25519PrivateKey.generate(), NEW_USER, new) for i in (1, 2, 3)]
    for f, gid in zip(forged, ("genesis-1", "genesis-2", "genesis-3")):
        f["public_key"] = "ignored-by-server"  # even if a client sends one
    r = _add(client, csrf, {"signing_public_key": new, "signatures": forged})
    assert r.status_code == 403, r.text
    assert NEW_USER not in repo.get_genesis_nodes()


def test_two_of_four_is_not_a_quorum(env):
    client, repo, keys, csrf = env
    new = _pem(Ed25519PrivateKey.generate())
    sigs = [_sig(g, keys[g], NEW_USER, new) for g in ("genesis-1", "genesis-2")]
    assert _add(client, csrf, {"signing_public_key": new, "signatures": sigs}).status_code == 403


def test_duplicate_signer_counts_once(env):
    client, repo, keys, csrf = env
    new = _pem(Ed25519PrivateKey.generate())
    s = _sig("genesis-1", keys["genesis-1"], NEW_USER, new)
    assert _add(client, csrf, {"signing_public_key": new, "signatures": [s, dict(s), dict(s)]}).status_code == 403


def test_signature_for_a_different_key_does_not_count(env):
    """Signers approved key A; the request substitutes key B."""
    client, repo, keys, csrf = env
    approved, substituted = _pem(Ed25519PrivateKey.generate()), _pem(Ed25519PrivateKey.generate())
    sigs = [_sig(g, keys[g], NEW_USER, approved) for g in ("genesis-1", "genesis-2", "genesis-3")]
    assert _add(client, csrf, {"signing_public_key": substituted, "signatures": sigs}).status_code == 403


def test_three_real_signatures_add_the_node_with_its_key(env):
    client, repo, keys, csrf = env
    new_key = Ed25519PrivateKey.generate()
    new = _pem(new_key)
    sigs = [_sig(g, keys[g], NEW_USER, new) for g in ("genesis-1", "genesis-2", "genesis-3")]
    r = _add(client, csrf, {"signing_public_key": new, "signatures": sigs, "notes": "quorum"})
    assert r.status_code == 200, r.text
    assert r.json()["trust_score"] == 1.0
    assert repo.get_genesis_signing_keys()[NEW_USER] == new


def test_small_network_needs_every_keyed_member_but_is_not_bricked(small_env):
    client, repo, keys, csrf = small_env
    new = _pem(Ed25519PrivateKey.generate())
    one = [_sig("genesis-1", keys["genesis-1"], NEW_USER, new)]
    assert _add(client, csrf, {"signing_public_key": new, "signatures": one}).status_code == 403
    both = one + [_sig("genesis-2", keys["genesis-2"], NEW_USER, new)]
    assert _add(client, csrf, {"signing_public_key": new, "signatures": both}).status_code == 200


def test_invalid_signing_key_is_rejected(env):
    client, repo, keys, csrf = env
    assert _add(client, csrf, {"signing_public_key": "not a key", "signatures": []}).status_code == 400


def test_signing_key_can_be_registered_once_only(tmp_path, monkeypatch):
    db = str(tmp_path / "vouch.db")
    monkeypatch.setenv("DATABASE_PATH", db)
    repo = VouchRepository(db)
    repo.add_genesis_node("genesis-1", added_by="legacy")  # pre-key genesis node
    app.dependency_overrides[get_current_user] = lambda: User(id="genesis-1", name="g", created_at=datetime.now(UTC))
    try:
        client = TestClient(app)
        csrf = {"X-CSRF-Token": client.post("/auth/csrf-token").json()["csrf_token"]}
        k1, k2 = _pem(Ed25519PrivateKey.generate()), _pem(Ed25519PrivateKey.generate())
        assert client.post("/vouch/genesis/signing-key", json={"signing_public_key": k1}, headers=csrf).status_code == 200
        assert client.post("/vouch/genesis/signing-key", json={"signing_public_key": k2}, headers=csrf).status_code == 409
        assert repo.get_genesis_signing_keys()["genesis-1"] == k1
    finally:
        app.dependency_overrides.pop(get_current_user, None)
