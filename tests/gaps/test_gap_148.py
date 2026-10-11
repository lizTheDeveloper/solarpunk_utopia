"""GAP-148: Fork rights: consent respond has no ownership check.

Acceptance (from triage): User B responding to user A's consent_id ->
403/404 and the response stays NULL in the database.

A connection-export consent record is addressed to exactly one person
(``connection_id`` - the person whose contact info someone wants to take).
Only that person may answer it. Today POST /api/fork-rights/
connection-consents/respond accepts the consent_id from the body and writes
the response for ANY logged-in user, so anyone who learns a consent id can
answer on the addressed user's behalf.
"""
import sqlite3
from datetime import datetime, timedelta, UTC

import httpx
import pytest
from fastapi import FastAPI

import app.database.db as db_module
from app.api.auth import router as auth_router
from app.api.fork_rights import router as fork_rights_router
from app.models.fork_rights import ConnectionExportConsent
from app.repositories.fork_rights_repository import ForkRightsRepository

RESPOND_URL = "/api/fork-rights/connection-consents/respond"


@pytest.fixture
def fork_env(tmp_path, monkeypatch):
    """Real auth + fork-rights routers against throwaway databases.

    The fork rights service resolves its SQLite DB relative to the working
    directory (data/valueflows.db), so chdir-ing into tmp_path isolates it.
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.setattr(db_module, "DB_DIR", tmp_path / "data")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "data" / "gap148.db")

    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(fork_rights_router)
    return app, str(tmp_path / "data" / "valueflows.db")


@pytest.fixture
async def client(fork_env):
    app, _ = fork_env
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as c:
        yield c


async def _register(client, name: str):
    r = await client.post("/auth/register", json={"name": name, "password": "correct horse battery staple"})
    assert r.status_code == 200, r.text
    body = r.json()
    return body["user"]["id"], body["token"]


def _seed_consent(vf_db: str, consent_id: str, requester_id: str, connection_id: str):
    repo = ForkRightsRepository(vf_db)
    consent = ConnectionExportConsent(
        id=consent_id,
        requester_id=requester_id,
        connection_id=connection_id,
        asked_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(days=7),
    )
    repo.create_consent_request(consent)
    return consent


def _consent_row(vf_db: str, consent_id: str):
    conn = sqlite3.connect(vf_db)
    try:
        return conn.execute(
            "SELECT response, responded_at FROM connection_export_consents WHERE id = ?",
            (consent_id,),
        ).fetchone()
    finally:
        conn.close()


async def test_user_b_cannot_respond_to_user_a_consent(fork_env, client):
    """Bob answering Alice's consent request must be refused, and the
    record must remain unanswered (response NULL)."""
    _, vf_db = fork_env

    alice_id, _ = await _register(client, "Alice")
    bob_id, bob_token = await _register(client, "Bob")
    assert bob_id != alice_id

    _seed_consent(vf_db, "consent-alice-1", "user:departing", alice_id)

    r = await client.post(
        RESPOND_URL,
        json={"consent_id": "consent-alice-1", "allow": True},
        headers={"Authorization": f"Bearer {bob_token}"},
    )
    assert r.status_code in (403, 404), r.text

    response, responded_at = _consent_row(vf_db, "consent-alice-1")
    assert response is None, "another user's response was recorded"
    assert responded_at is None


async def test_responding_to_unknown_consent_is_not_found(fork_env, client):
    """A consent id that does not exist must be 404, not a silent success."""
    _, _ = fork_env
    _, token = await _register(client, "Carol")

    r = await client.post(
        RESPOND_URL,
        json={"consent_id": "consent-does-not-exist", "allow": True},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 404, r.text


async def test_addressee_can_still_respond(fork_env, client):
    """Positive control: the person the consent is addressed to can answer."""
    _, vf_db = fork_env
    alice_id, alice_token = await _register(client, "Alice")

    _seed_consent(vf_db, "consent-alice-2", "user:departing", alice_id)

    r = await client.post(
        RESPOND_URL,
        json={"consent_id": "consent-alice-2", "allow": False},
        headers={"Authorization": f"Bearer {alice_token}"},
    )
    assert r.status_code == 200, r.text

    response, responded_at = _consent_row(vf_db, "consent-alice-2")
    assert response == "deny"
    assert responded_at is not None
