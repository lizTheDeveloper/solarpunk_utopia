"""P1 acceptance: people are known by name, never by raw user ID.

- Registering provisions the user's E2E message keys, so the first
  message works without any extra setup.
- GET /messages/people returns the people you can write to (circle
  members and message-thread participants) by display name; it never
  includes yourself and never invents names for accounts that are gone.
- GET /messages/threads carries participant names for the UI.
- GET /cells/{id}/members carries display names (and the voucher's
  name) so member lists stop showing "User 1a2b3c4d".
"""
import uuid

import httpx
import pytest
import pytest_asyncio

import app.database.db as db_module
from app.api.auth import router as auth_router
from app.api.cells import router as cells_router
from app.api.messages import router as messages_router

PASSWORD = "correct horse battery staple"


@pytest.fixture
def names_app(tmp_path, monkeypatch):
    """Real auth + messages + cells routers on a throwaway database."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(db_module, "DB_DIR", tmp_path / "data")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "data" / "names.db")

    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(messages_router)
    app.include_router(cells_router)
    return app


@pytest_asyncio.fixture
async def names_client(names_app):
    transport = httpx.ASGITransport(app=names_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    await db_module.close_db()


async def _register(client, name):
    resp = await client.post(
        "/auth/register", json={"name": name, "password": PASSWORD}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return body["user"]["id"], body["token"], name


async def _add_cell_members(db, cell_id, user_ids, vouched_by=None):
    now = "2026-10-10T00:00:00"
    for uid in user_ids:
        await db.execute(
            """
            INSERT INTO cell_memberships (
                id, cell_id, user_id, role, joined_at, vouched_by, is_active
            ) VALUES (?, ?, ?, 'member', ?, ?, 1)
            """,
            (str(uuid.uuid4()), cell_id, uid, now, vouched_by),
        )
    await db.commit()


async def test_register_provisions_message_keys(names_client):
    client = names_client
    _, token, _ = await _register(client, "Alice")

    resp = await client.get("/messages/keys", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["public_key"]


async def test_people_lists_circle_and_thread_participants_by_name(names_client):
    client = names_client
    alice_id, token_alice, _ = await _register(client, "Alice")
    bob_id, _, _ = await _register(client, "Bob")
    carol_id, token_carol, _ = await _register(client, "Carol")

    db = await db_module.get_db()
    cell_id = str(uuid.uuid4())
    await db.execute(
        """
        INSERT INTO cells (id, name, created_at, member_count, max_members, is_accepting_members)
        VALUES (?, 'River Cell', '2026-10-10T00:00:00', 2, 50, 1)
        """,
        (cell_id,),
    )
    await _add_cell_members(db, cell_id, [alice_id, bob_id])

    # Carol has a message thread with Alice
    resp = await client.post(
        "/messages/",
        json={"recipient_id": alice_id, "content": "hello!"},
        headers={"Authorization": f"Bearer {token_carol}"},
    )
    assert resp.status_code == 200, resp.text

    # Dave had a thread with Alice, then left (account deleted). The thread
    # row outlives the account; /people must not show a raw ID for it.
    dave_id, _, _ = await _register(client, "Dave")
    resp = await client.post(
        "/messages/",
        json={"recipient_id": dave_id, "content": "hey dave"},
        headers={"Authorization": f"Bearer {token_alice}"},
    )
    assert resp.status_code == 200, resp.text
    await db.execute("DELETE FROM users WHERE id = ?", (dave_id,))
    await db.commit()

    resp = await client.get(
        "/messages/people", headers={"Authorization": f"Bearer {token_alice}"}
    )
    assert resp.status_code == 200, resp.text
    people = resp.json()

    by_id = {p["id"]: p for p in people}
    # Circle member by name, not by raw ID
    assert by_id[bob_id] == {"id": bob_id, "name": "Bob", "sources": ["circle"]}
    # Thread participant (not in the circle) by name
    assert by_id[carol_id] == {"id": carol_id, "name": "Carol", "sources": ["thread"]}
    # Never yourself, never an account that is gone
    assert alice_id not in by_id
    assert dave_id not in by_id


async def test_people_requires_authentication(names_client):
    client = names_client
    resp = await client.get("/messages/people")
    assert resp.status_code == 401


async def test_threads_carry_participant_names(names_client):
    client = names_client
    alice_id, token_alice, _ = await _register(client, "Alice")
    bob_id, token_bob, _ = await _register(client, "Bob")

    resp = await client.post(
        "/messages/",
        json={"recipient_id": bob_id, "content": "hi bob"},
        headers={"Authorization": f"Bearer {token_alice}"},
    )
    assert resp.status_code == 200, resp.text
    thread_id = resp.json()["thread_id"]

    resp = await client.get(
        "/messages/threads", headers={"Authorization": f"Bearer {token_alice}"}
    )
    assert resp.status_code == 200, resp.text
    threads = [t for t in resp.json() if t["id"] == thread_id]
    assert len(threads) == 1
    assert threads[0]["participant_names"] == {
        alice_id: "Alice",
        bob_id: "Bob",
    }


async def test_cell_members_show_display_names(names_client):
    client = names_client
    alice_id, token_alice, _ = await _register(client, "Alice")
    bob_id, _, _ = await _register(client, "Bob")
    carol_id, _, _ = await _register(client, "Carol")

    resp = await client.post(
        "/cells/", json={"name": "River Cell"},
        headers={"Authorization": f"Bearer {token_alice}"},
    )
    assert resp.status_code == 200, resp.text
    cell_id = resp.json()["id"]

    db = await db_module.get_db()
    await _add_cell_members(db, cell_id, [bob_id, carol_id], vouched_by=alice_id)

    resp = await client.get(
        f"/cells/{cell_id}/members", headers={"Authorization": f"Bearer {token_alice}"}
    )
    assert resp.status_code == 200, resp.text
    members = {m["user_id"]: m for m in resp.json()}

    assert members[alice_id]["display_name"] == "Alice"
    assert members[bob_id]["display_name"] == "Bob"
    assert members[bob_id]["vouched_by_name"] == "Alice"
    assert members[carol_id]["display_name"] == "Carol"
