"""
GAP-106 acceptance test: Genesis Node Addition Requires Multi-Sig.

Root cause under test:
- POST /vouch/genesis/add/{user_id} took no signature parameters at all;
  its only authorization check was "is the caller an existing genesis
  node", so any single genesis node could seed a new trust node with
  score 1.0 (the docstring even conceded "In production, this should
  require multi-sig or steward consensus").

Passes when:
1. A caller who IS an existing genesis node, POSTing with no co-signatures,
   gets 403 and the new user does NOT appear in GET /vouch/genesis.
2. The same POST with valid Ed25519 signatures from 3 distinct existing
   genesis nodes gets 200 and the new user appears in the genesis list
   with trust 1.0.
3. Fewer than 3 valid signatures, or signatures from non-genesis users,
   are not enough (403).
"""

import base64
import pytest
from datetime import datetime, UTC
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app.main import app
from app.auth.middleware import get_current_user
from app.auth.models import User
from app.database.vouch_repository import VouchRepository
from app.models.vouch import GENESIS_MULTISIG_THRESHOLD
from app.services.web_of_trust_service import genesis_add_payload

NEW_USER = "genesis-newbie"


def _csrf(client: TestClient) -> dict:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


def _public_key_pem(private_key: Ed25519PrivateKey) -> str:
    return private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")


def _signature_entry(gid: str, keys: dict, user_id: str) -> dict:
    sig = keys[gid].sign(genesis_add_payload(user_id).encode("utf-8"))
    return {
        "signer_id": gid,
        "public_key": _public_key_pem(keys[gid]),
        "signature": base64.b64encode(sig).decode("utf-8"),
    }


@pytest.fixture
def genesis_env(tmp_path, monkeypatch):
    """Real app DB with 4 existing genesis nodes, each holding a real
    Ed25519 keypair. Caller is genesis-1."""
    db_path = str(tmp_path / "vouch.db")
    monkeypatch.setenv("DATABASE_PATH", db_path)
    repo = VouchRepository(db_path)

    keys = {}
    for i in range(1, 5):
        gid = f"genesis-{i}"
        keys[gid] = Ed25519PrivateKey.generate()
        repo.add_genesis_node(gid, added_by="bootstrap")

    app.dependency_overrides[get_current_user] = lambda: User(
        id="genesis-1", name="genesis-1", created_at=datetime.now(UTC)
    )
    client = TestClient(app)
    yield client, repo, keys
    app.dependency_overrides.pop(get_current_user, None)


def test_single_genesis_without_cosingers_cannot_add_genesis(genesis_env):
    """A single genesis node with no co-signatures must get 403 and no
    genesis node must be created."""
    client, repo, keys = genesis_env
    headers = _csrf(client)

    resp = client.post(
        f"/vouch/genesis/add/{NEW_USER}",
        json={"notes": "", "signatures": []},
        headers=headers,
    )
    assert resp.status_code == 403, resp.text
    assert NEW_USER not in repo.get_genesis_nodes()

    listing = client.get("/vouch/genesis")
    assert listing.status_code == 200
    assert NEW_USER not in listing.json()["genesis_nodes"]


def test_two_signatures_are_insufficient(genesis_env):
    """Fewer than GENESIS_MULTISIG_THRESHOLD valid co-signatures -> 403."""
    client, repo, keys = genesis_env
    headers = _csrf(client)

    assert GENESIS_MULTISIG_THRESHOLD >= 3
    body = {
        "notes": "co-signers: genesis-1, genesis-2",
        "signatures": [
            _signature_entry("genesis-1", keys, NEW_USER),
            _signature_entry("genesis-2", keys, NEW_USER),
        ],
    }
    resp = client.post(
        f"/vouch/genesis/add/{NEW_USER}", json=body, headers=headers
    )
    assert resp.status_code == 403, resp.text
    assert NEW_USER not in repo.get_genesis_nodes()


def test_duplicate_signers_do_not_count_twice(genesis_env):
    """The same signer's signature repeated does not reach the threshold."""
    client, repo, keys = genesis_env
    headers = _csrf(client)

    entry = _signature_entry("genesis-1", keys, NEW_USER)
    body = {"signatures": [entry, dict(entry), dict(entry)]}
    resp = client.post(
        f"/vouch/genesis/add/{NEW_USER}", json=body, headers=headers
    )
    assert resp.status_code == 403, resp.text
    assert NEW_USER not in repo.get_genesis_nodes()


def test_non_genesis_signature_does_not_count(genesis_env):
    """A validly-signed entry from a non-genesis user does not count."""
    client, repo, keys = genesis_env
    headers = _csrf(client)

    outsider = Ed25519PrivateKey.generate()
    outsider_entry = {
        "signer_id": "outsider",
        "public_key": _public_key_pem(outsider),
        "signature": base64.b64encode(
            outsider.sign(genesis_add_payload(NEW_USER).encode("utf-8"))
        ).decode("utf-8"),
    }
    body = {
        "signatures": [
            _signature_entry("genesis-1", keys, NEW_USER),
            _signature_entry("genesis-2", keys, NEW_USER),
            outsider_entry,
        ],
    }
    resp = client.post(
        f"/vouch/genesis/add/{NEW_USER}", json=body, headers=headers
    )
    assert resp.status_code == 403, resp.text
    assert NEW_USER not in repo.get_genesis_nodes()


def test_three_genesis_csignatures_add_new_genesis(genesis_env):
    """3 distinct valid Ed25519 signatures from existing genesis nodes
    must add the node with trust 1.0."""
    client, repo, keys = genesis_env
    headers = _csrf(client)

    body = {
        "notes": "community meeting quorum",
        "signatures": [
            _signature_entry("genesis-1", keys, NEW_USER),
            _signature_entry("genesis-2", keys, NEW_USER),
            _signature_entry("genesis-3", keys, NEW_USER),
        ],
    }
    resp = client.post(
        f"/vouch/genesis/add/{NEW_USER}", json=body, headers=headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["trust_score"] == 1.0

    assert NEW_USER in repo.get_genesis_nodes()
    listing = client.get("/vouch/genesis")
    assert NEW_USER in listing.json()["genesis_nodes"]

    status = client.get(f"/vouch/status/{NEW_USER}", headers=headers)
    assert status.status_code == 200
    assert status.json()["computed_trust"] == 1.0
    assert status.json()["is_genesis"] is True


def test_tampered_signature_is_rejected(genesis_env):
    """A signature over a different payload (wrong new-user id) must not
    count toward the threshold."""
    client, repo, keys = genesis_env
    headers = _csrf(client)

    entries = [
        _signature_entry("genesis-1", keys, NEW_USER),
        _signature_entry("genesis-2", keys, NEW_USER),
        # genesis-3 signed for a DIFFERENT user
        _signature_entry("genesis-3", keys, "someone-else"),
    ]
    resp = client.post(
        f"/vouch/genesis/add/{NEW_USER}",
        json={"signatures": entries},
        headers=headers,
    )
    assert resp.status_code == 403, resp.text
    assert NEW_USER not in repo.get_genesis_nodes()
