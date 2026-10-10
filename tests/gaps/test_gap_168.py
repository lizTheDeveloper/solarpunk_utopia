"""GAP-168 acceptance: DELETE /vf/commitments/{id} must verify ownership.

The triage found the ownership check was a facade: it read
commitment.provider / commitment.receiver, attributes that do not exist on
the Commitment model or in the commitments table, so every DELETE raised
AttributeError and was swallowed into a 400 with the raw internal error in
the detail. No user - owner or not - could ever delete.

Acceptance:
1. Seed a commitment whose provider is user A; authenticate as A (valid
   session token) and DELETE -> 200 and the row removed from the DB.
2. Authenticate as user C (neither provider nor receiver) and DELETE the
   same id -> 403 with the commitment still present in the DB.
Plus: the receiver may delete; unauthenticated is 401; the 403 detail must
not leak model internals; find_by_id must hydrate the party columns.
"""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from tests.gaps.support import (
    fetch_rows,
    register_user,
    seed_agent,
    seed_resource_spec,
    vf_env,  # noqa: F401  (fixture)
)

from valueflows_node.app.main import app


@pytest.fixture
def client(vf_env):
    with TestClient(app) as c:
        yield c


def _make_commitment(client, vf_env, provider_id, receiver_id):
    seed_agent(vf_env, provider_id, "provider")
    seed_agent(vf_env, receiver_id, "receiver")
    seed_resource_spec(vf_env, "spec:tomatoes", "food")
    resp = client.post(
        "/vf/commitments",
        json={
            "provider": provider_id,
            "receiver": receiver_id,
            "resource_spec_id": "spec:tomatoes",
            "quantity": 3,
            "unit": "lbs",
        },
    )
    assert resp.status_code == 200, f"setup POST failed: {resp.status_code} {resp.text}"
    return resp.json()["commitment"]["id"]


def _row_present(vf_env, cid):
    rows = fetch_rows(vf_env, "SELECT id FROM commitments WHERE id = ?", (cid,))
    return bool(rows)


def test_provider_can_delete_own_commitment(client, vf_env):
    """(1) Provider A deletes -> 200, row removed from the commitments table."""
    user_a, token_a = register_user("Alice")
    user_b, _ = register_user("Bob")
    cid = _make_commitment(client, vf_env, user_a.id, user_b.id)

    resp = client.delete(
        f"/vf/commitments/{cid}", headers={"Authorization": f"Bearer {token_a}"}
    )
    assert resp.status_code == 200, f"Provider DELETE should be 200, got {resp.status_code}: {resp.text}"
    assert not _row_present(vf_env, cid), "Row must be removed from the commitments table"


def test_receiver_can_delete_own_commitment(client, vf_env):
    """The receiver is a party to the commitment and may delete it too."""
    user_a, _ = register_user("Alice")
    user_b, token_b = register_user("Bob")
    cid = _make_commitment(client, vf_env, user_a.id, user_b.id)

    resp = client.delete(
        f"/vf/commitments/{cid}", headers={"Authorization": f"Bearer {token_b}"}
    )
    assert resp.status_code == 200, f"Receiver DELETE should be 200, got {resp.status_code}: {resp.text}"
    assert not _row_present(vf_env, cid), "Row must be removed from the commitments table"


def test_third_party_gets_403_and_row_persists(client, vf_env):
    """(2) Non-party C -> 403, commitment still present, no internal leakage."""
    user_a, _ = register_user("Alice")
    user_b, _ = register_user("Bob")
    user_c, token_c = register_user("Cara")
    cid = _make_commitment(client, vf_env, user_a.id, user_b.id)

    resp = client.delete(
        f"/vf/commitments/{cid}", headers={"Authorization": f"Bearer {token_c}"}
    )
    assert resp.status_code == 403, f"Third party should get 403, got {resp.status_code}: {resp.text}"
    assert _row_present(vf_env, cid), "Third-party DELETE must not remove the commitment"

    detail = str(resp.json().get("detail", "")).lower()
    assert "no attribute" not in detail, f"403 detail leaks a Python AttributeError: {detail}"
    assert "commitment' object" not in detail, f"403 detail leaks model internals: {detail}"


def test_unauthenticated_delete_rejected(client, vf_env):
    """No token -> 401 (require_auth), row untouched."""
    user_a, _ = register_user("Alice")
    user_b, _ = register_user("Bob")
    cid = _make_commitment(client, vf_env, user_a.id, user_b.id)

    resp = client.delete(f"/vf/commitments/{cid}")
    assert resp.status_code == 401, f"Unauthenticated DELETE should be 401, got {resp.status_code}"
    assert _row_present(vf_env, cid)


def test_delete_db_error_does_not_leak_internals(client, vf_env):
    """A backend DB failure on DELETE must not echo raw SQL/internal error
    text back to the client (the triage flagged 400s carrying the raw
    AttributeError string; the same blanket handler leaks SQL errors)."""
    import sqlite3

    user_a, token_a = register_user("Alice")
    user_b, _ = register_user("Bob")
    cid = _make_commitment(client, vf_env, user_a.id, user_b.id)

    # Simulate a backend DB failure through the public interface
    conn = sqlite3.connect(vf_env["vf_db_path"])
    conn.execute("DROP TABLE commitments")
    conn.commit()
    conn.close()

    resp = client.delete(
        f"/vf/commitments/{cid}", headers={"Authorization": f"Bearer {token_a}"}
    )
    assert resp.status_code == 400, f"expected 400 on DB failure, got {resp.status_code}: {resp.text}"
    detail = str(resp.json().get("detail", "")).lower()
    assert "no such table" not in detail, f"400 detail leaks a SQL error: {detail}"
    assert "commitments" not in detail, f"400 detail leaks table internals: {detail}"


def test_find_by_id_hydrates_party_columns(vf_env):
    """base_repo.find_by_id hydration must populate provider_id/receiver_id
    from the persisted row (the triage noted from_dict never set them)."""
    from valueflows_node.app.models.vf.commitment import Commitment
    from valueflows_node.app.repositories.vf.commitment_repo import CommitmentRepository

    user_a, _ = register_user("Alice")
    user_b, _ = register_user("Bob")
    seed_agent(vf_env, user_a.id, "Alice")
    seed_agent(vf_env, user_b.id, "Bob")
    seed_resource_spec(vf_env, "spec:tomatoes", "food")

    commitment = Commitment(
        id="commitment:gap168-hydration",
        agent_id=user_a.id,
        action="deliver",
        provider_id=user_a.id,
        receiver_id=user_b.id,
        resource_spec_id="spec:tomatoes",
        quantity=2,
        unit="lbs",
        created_at=datetime.now(),
    )
    vf_db = vf_env["vf_db"]
    repo = CommitmentRepository(vf_db.conn)
    repo.create(commitment)

    loaded = repo.find_by_id("commitment:gap168-hydration")
    assert loaded is not None
    assert loaded.provider_id == user_a.id
    assert loaded.receiver_id == user_b.id
