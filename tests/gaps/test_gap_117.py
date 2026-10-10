"""GAP-117: Mesh message bundle uses bundle.id (attribute is bundleId) -> 500.

Acceptance (from triage):
  With user_keys seeded, POST /messages/ -> 200; messages.bundle_id starts
  with b:sha256: and exists in bundles outbox.
"""
import base64
import sqlite3


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def register_user(client, name: str):
    """Register via /auth/register. Returns (user_id, token)."""
    r = await client.post(
        "/auth/register", json={"name": name, "password": "correct horse battery staple"}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    return body["user"]["id"], body["token"]


async def test_send_message_creates_dtn_bundle_in_outbox(mesh_client, tmp_path):
    client = mesh_client

    a_id, a_token = await register_user(client, "Alice-117")
    b_id, b_token = await register_user(client, "Bob-117")

    # Seed real X25519 keypairs for both users (the acceptance precondition)
    r = await client.post("/messages/keys", headers=auth_headers(a_token))
    assert r.status_code == 200, r.text
    r = await client.post("/messages/keys", headers=auth_headers(b_token))
    assert r.status_code == 200, r.text

    # POST /messages/ must succeed (not 500)
    r = await client.post(
        "/messages/",
        json={"recipient_id": b_id, "content": "hello mesh"},
        headers=auth_headers(a_token),
    )
    assert r.status_code == 200, r.text
    sent = r.json()
    message_id = sent["id"]

    # messages.bundle_id must be a real content-addressed bundle ID
    conn = sqlite3.connect(str(tmp_path / "data" / "gap.db"))
    try:
        row = conn.execute(
            "SELECT bundle_id FROM messages WHERE id = ?", (message_id,)
        ).fetchone()
        assert row is not None, "message row missing"
        bundle_id = row[0]
        assert bundle_id, "messages.bundle_id is NULL"
        assert bundle_id.startswith("b:sha256:"), (
            f"messages.bundle_id does not start with b:sha256: {bundle_id!r}"
        )

        # The bundle must exist in the bundles outbox
        outbox = conn.execute(
            "SELECT bundleId, payloadType, payload FROM bundles "
            "WHERE bundleId = ? AND queue = 'outbox'",
            (bundle_id,),
        ).fetchone()
        assert outbox is not None, (
            f"bundle {bundle_id!r} not found in bundles outbox"
        )
    finally:
        conn.close()
