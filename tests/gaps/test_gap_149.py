"""GAP-149: Security status has_backup never written.

Acceptance (from triage): After seed-phrase backup via API,
GET /api/security/status returns has_backup true.

GET /api/security/status reads ``has_backup`` out of user settings, but
nothing in the codebase ever writes it: there was no API to back up a seed
phrase at all. POST /api/panic/seed-phrase/generate returns a fresh phrase
and stores nothing, and the seed_phrase_recoveries table (with its
seed_phrase_encrypted column) had no read or write code. So has_backup was
permanently False no matter what the user did.
"""
import base64
import sqlite3

import httpx
import pytest
from fastapi import FastAPI

import app.database.db as db_module
from app.api.auth import router as auth_router
from app.api.panic import router as panic_router
from app.api.security_status import router as security_router
from app.crypto.encryption import decrypt_seed_phrase, generate_bip39_seed_phrase

PASSWORD = "correct horse battery staple"


@pytest.fixture
def sec_env(tmp_path, monkeypatch):
    """Real auth + panic + security routers against throwaway databases.

    Both the panic service and the fork-style services resolve their
    SQLite DB relative to the working directory, so chdir-ing into
    tmp_path isolates them.
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.delenv("PANIC_DB_PATH", raising=False)
    monkeypatch.setattr(db_module, "DB_DIR", tmp_path / "data")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "data" / "gap149.db")

    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(panic_router)
    app.include_router(security_router)
    return app


@pytest.fixture
async def client(sec_env):
    transport = httpx.ASGITransport(app=sec_env)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as c:
        yield c


async def _register(client, name: str):
    r = await client.post("/auth/register", json={"name": name, "password": "correct horse battery staple"})
    assert r.status_code == 200, r.text
    body = r.json()
    return body["user"]["id"], {"Authorization": f"Bearer {body['token']}"}


async def _status(client, auth: dict) -> dict:
    r = await client.get("/api/security/status", headers=auth)
    assert r.status_code == 200, r.text
    return r.json()["security_status"]


async def test_seed_phrase_backup_reflected_in_security_status(sec_env, client):
    user_id, auth = await _register(client, "Rosa")

    # Before any backup: honestly False.
    assert (await _status(client, auth))["has_backup"] is False

    seed_phrase = generate_bip39_seed_phrase(word_count=12)
    r = await client.post(
        "/api/panic/seed-phrase/backup",
        json={"seed_phrase": seed_phrase, "password": PASSWORD},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    assert seed_phrase not in r.text, "plaintext seed phrase echoed in response"

    # After the backup: has_backup is True, with the real method.
    status = await _status(client, auth)
    assert status["has_backup"] is True
    assert status["backup_method"] == "seed_phrase"

    # The panic status endpoint reports the same real state.
    r = await client.get("/api/panic/status", headers=auth)
    assert r.status_code == 200, r.text
    assert r.json()["seed_phrase_backup"]["has_backup"] is True

    # What is stored is a real encrypted copy: not the plaintext, and
    # decryptable with the user's password back to the exact phrase.
    conn = sqlite3.connect("data/solarpunk.db")
    row = conn.execute(
        "SELECT seed_phrase_encrypted FROM seed_phrase_recoveries WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    conn.close()
    assert row is not None, "backup was not persisted"
    stored = row[0]
    assert stored != seed_phrase, "seed phrase stored in plaintext"
    assert decrypt_seed_phrase(base64.b64decode(stored), PASSWORD) == seed_phrase


async def test_backup_is_per_user(sec_env, client):
    _, first_auth = await _register(client, "Rosa")
    seed_phrase = generate_bip39_seed_phrase(word_count=12)
    r = await client.post(
        "/api/panic/seed-phrase/backup",
        json={"seed_phrase": seed_phrase, "password": PASSWORD},
        headers=first_auth,
    )
    assert r.status_code == 200, r.text

    _, second_auth = await _register(client, "Sal")
    assert (await _status(client, second_auth))["has_backup"] is False


async def test_backup_rejects_invalid_seed_phrase(sec_env, client):
    _, auth = await _register(client, "Rosa")

    r = await client.post(
        "/api/panic/seed-phrase/backup",
        json={"seed_phrase": "this is not a valid bip39 phrase at all", "password": PASSWORD},
        headers=auth,
    )
    assert r.status_code == 400, r.text

    # Nothing was stored: status is still honestly False.
    assert (await _status(client, auth))["has_backup"] is False


async def test_backup_requires_auth(client):
    r = await client.post(
        "/api/panic/seed-phrase/backup",
        json={"seed_phrase": "any phrase", "password": PASSWORD},
    )
    assert r.status_code == 401


def test_panic_wipe_deletes_the_encrypted_seed_backup(tmp_path):
    """After a duress wipe nothing crackable into the root key may remain on the device."""
    import sqlite3
    from app.services.panic_service import PanicService
    from mnemonic import Mnemonic
    svc = PanicService(db_path=str(tmp_path / "panic.db"))
    phrase = Mnemonic("english").generate(128)
    svc.backup_seed_phrase("u-wipe", phrase, "a strong backup passphrase")
    assert svc.has_seed_phrase_backup("u-wipe")
    svc._secure_wipe("u-wipe", "test")
    assert not svc.has_seed_phrase_backup("u-wipe")


def test_seed_backup_password_must_meet_the_password_policy(tmp_path):
    import pytest
    from app.services.panic_service import PanicService
    from mnemonic import Mnemonic
    svc = PanicService(db_path=str(tmp_path / "panic.db"))
    with pytest.raises(ValueError):
        svc.backup_seed_phrase("u-weak", Mnemonic("english").generate(128), "1234")
