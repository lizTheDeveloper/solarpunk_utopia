"""GAP-069 acceptance: /vf/commitments must actually create and manage commitments.

The triage found the "manage" half of the endpoint was a facade:
1. POST always 400s (KeyError 'agent_id' in Commitment.from_dict).
2. PATCH is a silent no-op (nothing is ever written, yet it returns "updated").
3. DELETE always 400s (AttributeError: 'Commitment' object has no attribute 'provider').
4. The frontend getCommitments resolves to a {commitments, count} object, not an array.

These tests drive the real FastAPI app (TestClient) against a temp database.
"""
import re

import pytest
from fastapi.testclient import TestClient

from tests.gaps.support import (
    PROJECT_ROOT,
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


def _create_commitment(client, vf_env, provider_id, receiver_id):
    """Create a commitment through the public POST endpoint; returns its id."""
    seed_agent(vf_env, provider_id, "provider")
    seed_agent(vf_env, receiver_id, "receiver")
    seed_resource_spec(vf_env, "spec:tomatoes", "food")

    resp = client.post(
        "/vf/commitments",
        json={
            "provider": provider_id,
            "receiver": receiver_id,
            "resource_spec_id": "spec:tomatoes",
            "quantity": 5,
            "unit": "lbs",
            "due": "2026-12-25T12:00:00",
        },
    )
    assert resp.status_code == 200, f"POST /vf/commitments failed: {resp.status_code} {resp.text}"
    return resp.json()["commitment"]["id"]


def test_post_create_commitment_is_visible_via_get(client, vf_env):
    """(1) POST with a valid CommitmentCreate body returns 200 and the
    commitment appears in GET /vf/commitments and GET /vf/commitments/{id}."""
    user_a, _ = register_user("Alice")
    user_b, _ = register_user("Bob")

    cid = _create_commitment(client, vf_env, user_a.id, user_b.id)

    listing = client.get("/vf/commitments")
    assert listing.status_code == 200, listing.text
    ids = [c["id"] for c in listing.json()["commitments"]]
    assert cid in ids, "Created commitment missing from GET /vf/commitments"

    one = client.get(f"/vf/commitments/{cid}")
    assert one.status_code == 200, one.text
    c = one.json()
    assert c["id"] == cid
    assert c["provider_id"] == user_a.id
    assert c["receiver_id"] == user_b.id
    assert c["resource_spec_id"] == "spec:tomatoes"
    assert c["quantity"] == 5
    assert c["unit"] == "lbs"
    assert c["due_date"] == "2026-12-25T12:00:00"


def test_patch_commitment_changes_row_in_db(client, vf_env):
    """(2) PATCH with a status/finished body changes the row in the DB,
    verified by re-SELECT (currently a silent no-op returning 'updated')."""
    user_a, _ = register_user("Alice")
    user_b, _ = register_user("Bob")
    cid = _create_commitment(client, vf_env, user_a.id, user_b.id)

    resp = client.patch(f"/vf/commitments/{cid}", json={"status": "in_progress"})
    assert resp.status_code == 200, resp.text
    rows = fetch_rows(vf_env, "SELECT status FROM commitments WHERE id = ?", (cid,))
    assert rows and rows[0]["status"] == "in_progress", (
        f"PATCH status did not change the DB row: {rows}"
    )

    resp = client.patch(f"/vf/commitments/{cid}", json={"finished": True})
    assert resp.status_code == 200, resp.text
    rows = fetch_rows(vf_env, "SELECT status FROM commitments WHERE id = ?", (cid,))
    assert rows and rows[0]["status"] == "fulfilled", (
        f"PATCH finished did not change the DB row: {rows}"
    )


def test_delete_commitment_owner_succeeds_third_party_forbidden(client, vf_env):
    """(3) DELETE with the provider's (or receiver's) auth token returns 200
    and the row is gone; a third party gets 403 (currently 400 AttributeError)."""
    user_a, token_a = register_user("Alice")
    user_b, token_b = register_user("Bob")
    user_c, token_c = register_user("Cara")

    cid = _create_commitment(client, vf_env, user_a.id, user_b.id)

    # Third party is refused and the row persists
    resp = client.delete(
        f"/vf/commitments/{cid}", headers={"Authorization": f"Bearer {token_c}"}
    )
    assert resp.status_code == 403, f"Third party should get 403, got {resp.status_code}: {resp.text}"
    rows = fetch_rows(vf_env, "SELECT id FROM commitments WHERE id = ?", (cid,))
    assert rows, "Third-party DELETE must not remove the commitment"

    # Provider succeeds and the row is gone
    resp = client.delete(
        f"/vf/commitments/{cid}", headers={"Authorization": f"Bearer {token_a}"}
    )
    assert resp.status_code == 200, f"Provider DELETE should get 200, got {resp.status_code}: {resp.text}"
    rows = fetch_rows(vf_env, "SELECT id FROM commitments WHERE id = ?", (cid,))
    assert not rows, "Provider DELETE must remove the commitment row"


def test_frontend_get_commitments_yields_array():
    """(4) valueflowsApi.getCommitments() must yield a JSON array of
    commitments, not the {commitments, count} wrapper object.

    The backend envelope is {commitments, count}; the client must unwrap it,
    exactly as getMatches/getExchanges in the same file already do. The
    frontend is TypeScript (no JS test runner in this repo), so the client
    function's source is asserted directly: it must extract the array from
    the wrapped response rather than return the raw envelope.
    """
    src = (PROJECT_ROOT / "frontend" / "src" / "api" / "valueflows.ts").read_text()
    match = re.search(r"getCommitments:\s*async[^{]*\{(.*?)\n  \},", src, re.S)
    assert match, "getCommitments not found in frontend/src/api/valueflows.ts"
    body = match.group(1)

    unwraps_envelope = "response.data.commitments" in body or "Array.isArray" in body
    assert unwraps_envelope, (
        "getCommitments returns the raw response (a {commitments, count} object) "
        "instead of unwrapping the commitments array"
    )
