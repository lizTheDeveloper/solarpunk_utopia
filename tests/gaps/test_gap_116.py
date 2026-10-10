"""GAP-116: Mesh messaging encryption must be real E2E, not base64.

Acceptance (from triage):
  (a) A POSTs plaintext 'hello world' to /messages/ for B -> 200
      (today it is 404 because no code ever populates user_keys)
  (b) base64.b64decode(encrypted_content) does not decode to the plaintext
  (c) B recovers the exact plaintext via a working decryption path
      (decrypted_content returned by GET /messages/threads/{id}/messages)
  (d) message_threads.last_message_preview does not contain the plaintext
"""
import base64
import sqlite3


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def register_user(client, name: str):
    """Register via /auth/register. Returns (user_id, token)."""
    r = await client.post("/auth/register", json={"name": name, "password": "correct horse battery staple"})
    assert r.status_code == 200, r.text
    body = r.json()
    return body["user"]["id"], body["token"]


async def test_send_message_is_really_encrypted_e2e(mesh_client, tmp_path):
    client = mesh_client

    a_id, a_token = await register_user(client, "Alice")
    b_id, b_token = await register_user(client, "Bob")

    # Provision real X25519 keypairs for both users (GAP-116: no key
    # provisioning existed, so user_keys was always empty and sending 404'd).
    r = await client.post("/messages/keys", headers=auth_headers(a_token))
    assert r.status_code == 200, r.text
    a_pub = r.json()["public_key"]

    r = await client.post("/messages/keys", headers=auth_headers(b_token))
    assert r.status_code == 200, r.text
    b_pub = r.json()["public_key"]

    assert a_pub != b_pub
    # Both keys must be real 32-byte X25519 public keys
    assert len(base64.b64decode(a_pub)) == 32
    assert len(base64.b64decode(b_pub)) == 32

    # (a) A sends B a plaintext message -> 200
    r = await client.post(
        "/messages/",
        json={"recipient_id": b_id, "content": "hello world"},
        headers=auth_headers(a_token),
    )
    assert r.status_code == 200, r.text
    sent = r.json()
    assert sent["sender_id"] == a_id
    assert sent["recipient_id"] == b_id

    # (b) what is stored/served is ciphertext, not base64-of-plaintext
    decoded = base64.b64decode(sent["encrypted_content"])
    assert decoded != b"hello world"
    assert b"hello world" not in decoded

    # The DB row must hold the same ciphertext (no plaintext anywhere)
    conn = sqlite3.connect(str(tmp_path / "data" / "gap.db"))
    try:
        stored = conn.execute(
            "SELECT encrypted_content FROM messages WHERE id = ?", (sent["id"],)
        ).fetchone()[0]
        stored_bytes = stored if isinstance(stored, bytes) else base64.b64decode(stored)
        assert b"hello world" not in stored_bytes
    finally:
        conn.close()

    # (c) B recovers the exact plaintext via the server decryption path
    r = await client.get(
        f"/messages/threads/{sent['thread_id']}/messages",
        headers=auth_headers(b_token),
    )
    assert r.status_code == 200, r.text
    messages = r.json()
    assert len(messages) == 1
    assert messages[0]["decrypted_content"] == "hello world"

    # (d) the thread preview must not leak the plaintext
    conn = sqlite3.connect(str(tmp_path / "data" / "gap.db"))
    try:
        preview = conn.execute(
            "SELECT last_message_preview FROM message_threads WHERE id = ?",
            (sent["thread_id"],),
        ).fetchone()[0]
    finally:
        conn.close()
    assert preview is None or "hello world" not in preview

    # A non-participant cannot read the thread at all
    c_id, c_token = await register_user(client, "Carol")
    r = await client.get(
        f"/messages/threads/{sent['thread_id']}/messages",
        headers=auth_headers(c_token),
    )
    assert r.status_code == 403
