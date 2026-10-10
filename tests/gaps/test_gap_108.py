"""GAP-108: No Auto-Lock on Inactivity (SAFETY-05) - backend half.

The frontend locks the UI after 120s of inactivity and the lock screen
unlocks via a PIN. That PIN must be verified server-side:

  - POST /auth/set-pin   stores the user's PIN (hashed, never plaintext)
  - POST /auth/verify-pin returns 200 for the user's stored PIN,
    401 for a wrong PIN, 400 if the user has no PIN set,
    401 if not authenticated

Drive through the public FastAPI interface with a temp database.
"""

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MIGRATIONS_DIR = REPO_ROOT / "app" / "database" / "migrations"

USERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT UNIQUE,
    created_at TEXT NOT NULL,
    last_login TEXT,
    settings TEXT DEFAULT '{}'
);
"""

SESSIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    token TEXT UNIQUE NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    """TestClient over the real app with a temp database (post-migration schema)."""
    db_path = tmp_path / "gap108.db"
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(USERS_SCHEMA)
    conn.executescript(SESSIONS_SCHEMA)
    # Apply the real GAP-108 migration that adds pin_hash to users
    for name in ("018_add_user_pin.sql", "019_add_user_password.sql", "020_add_user_name_key.sql"):
        conn.executescript((MIGRATIONS_DIR / name).read_text())
    conn.commit()
    conn.close()

    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.chdir(tmp_path)
    from app.main import app

    return TestClient(app)


def _register(client: TestClient, name: str) -> str:
    """A session for this person: registers once, then logs in with the password."""
    from tests.conftest import register_user
    return register_user(client, name)


def _stolen_session(name: str) -> str:
    """A session that did NOT come from a password login (e.g. a token lifted
    off an unlocked device). Password logins reset the PIN lockout by design,
    so lockout behaviour is tested against sessions like this one."""
    import os, sqlite3, secrets
    conn = sqlite3.connect(os.environ["DB_PATH"])
    uid = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()[0]
    tok = secrets.token_urlsafe(16)
    conn.execute("INSERT INTO sessions (id, user_id, token, expires_at, created_at) VALUES (?, ?, ?, ?, ?)",
                 (tok, uid, tok, "2099-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"))
    conn.commit(); conn.close()
    return tok


def _csrf(client: TestClient) -> str:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200, resp.text
    return resp.json()["csrf_token"]


def _headers(token: str, csrf: str) -> dict:
    return {"Authorization": f"Bearer {token}", "X-CSRF-Token": csrf}


def test_verify_pin_success_and_wrong_pin(client):
    """200 for the user's stored PIN, 401 for a wrong PIN."""
    token = _register(client, "ada")
    csrf = _csrf(client)

    set_resp = client.post(
        "/auth/set-pin", json={"pin": "1234"}, headers=_headers(token, csrf)
    )
    assert set_resp.status_code == 200, set_resp.text

    ok = client.post(
        "/auth/verify-pin", json={"pin": "1234"}, headers=_headers(token, csrf)
    )
    assert ok.status_code == 200, ok.text

    wrong = client.post(
        "/auth/verify-pin", json={"pin": "9999"}, headers=_headers(token, csrf)
    )
    assert wrong.status_code == 401, wrong.text


def test_verify_pin_requires_authentication(client):
    """No session token -> 401, even with a valid PIN format.

    (CSRF is satisfied so the request reaches the auth layer, where it must
    be rejected; the CSRF layer separately rejects tokenless POSTs with 403.)
    """
    _register(client, "ada")
    csrf = _csrf(client)
    resp = client.post("/auth/verify-pin", json={"pin": "1234"},
                       headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 401, resp.text


def test_verify_pin_without_pin_set_is_400(client):
    """A user who never set a PIN cannot verify one (honest 400, not a fake 200)."""
    token = _register(client, "bob")
    csrf = _csrf(client)
    resp = client.post(
        "/auth/verify-pin", json={"pin": "1234"}, headers=_headers(token, csrf)
    )
    assert resp.status_code == 400, resp.text


def test_pin_is_per_user(client):
    """User B cannot verify using user A's PIN."""
    ada_token = _register(client, "ada")
    bob_token = _register(client, "bob")
    csrf = _csrf(client)

    set_resp = client.post(
        "/auth/set-pin", json={"pin": "1234"}, headers=_headers(ada_token, csrf)
    )
    assert set_resp.status_code == 200, set_resp.text

    resp = client.post(
        "/auth/verify-pin", json={"pin": "1234"}, headers=_headers(bob_token, csrf)
    )
    assert resp.status_code == 400, (
        f"bob has no PIN of his own; expected 400, got {resp.status_code}: {resp.text}"
    )


def test_pin_not_stored_in_plaintext(client, tmp_path):
    """The database must hold a salted hash, never the raw PIN."""
    token = _register(client, "ada")
    csrf = _csrf(client)
    resp = client.post(
        "/auth/set-pin", json={"pin": "4321"}, headers=_headers(token, csrf)
    )
    assert resp.status_code == 200, resp.text

    conn = sqlite3.connect(tmp_path / "gap108.db")
    row = conn.execute(
        "SELECT pin_hash FROM users WHERE name = ?", ("ada",)
    ).fetchone()
    conn.close()

    assert row is not None and row[0], "pin_hash column was not populated"
    stored = row[0]
    assert "4321" not in stored, "raw PIN stored in database"
    # stored format: iterations$salt$hash (hex-encoded salt and digest)
    parts = stored.split("$")
    assert len(parts) == 3, f"unexpected pin_hash format: {stored!r}"
    assert parts[0].isdigit()
    int(parts[1], 16)
    int(parts[2], 16)


def test_set_pin_rejects_invalid_format(client):
    """PINs are 4-8 digits; anything else is rejected with 422."""
    token = _register(client, "ada")
    csrf = _csrf(client)
    for bad in ("12", "123456789", "abcd", ""):
        resp = client.post(
            "/auth/set-pin", json={"pin": bad}, headers=_headers(token, csrf)
        )
        assert resp.status_code == 422, f"pin={bad!r}: {resp.status_code} {resp.text}"


def test_pin_cannot_be_brute_forced_through_one_session(client):
    """After 5 wrong PINs the session is revoked: further guesses (even the right PIN) need a full login."""
    token = _register(client, "brute")
    csrf = _csrf(client)
    assert client.post("/auth/set-pin", json={"pin": "4321"}, headers=_headers(token, csrf)).status_code == 200

    for guess in ("0000", "1111", "2222", "3333"):
        assert client.post("/auth/verify-pin", json={"pin": guess}, headers=_headers(token, csrf)).status_code == 401
    # 5th wrong guess trips the lockout
    client.post("/auth/verify-pin", json={"pin": "5555"}, headers=_headers(token, csrf))

    after = client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(token, csrf))
    assert after.status_code == 401, "the session must be dead after too many wrong PINs"
    assert client.get("/auth/me", headers=_headers(token, csrf)).status_code == 401


def test_correct_pin_resets_the_failure_count(client):
    token = _register(client, "forgetful")
    csrf = _csrf(client)
    client.post("/auth/set-pin", json={"pin": "4321"}, headers=_headers(token, csrf))
    for _ in range(4):
        client.post("/auth/verify-pin", json={"pin": "0000"}, headers=_headers(token, csrf))
    assert client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(token, csrf)).status_code == 200
    for _ in range(4):
        client.post("/auth/verify-pin", json={"pin": "0000"}, headers=_headers(token, csrf))
    assert client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(token, csrf)).status_code == 200


def test_changing_an_existing_pin_requires_the_current_pin(client):
    """A locked session must not be able to just set a new PIN and unlock itself."""
    token = _register(client, "locked")
    csrf = _csrf(client)
    h = _headers(token, csrf)
    assert client.post("/auth/set-pin", json={"pin": "4321"}, headers=h).status_code == 200

    assert client.post("/auth/set-pin", json={"pin": "1111"}, headers=h).status_code == 401
    assert client.post("/auth/set-pin", json={"pin": "1111", "current_pin": "0000"}, headers=h).status_code == 401
    assert client.post("/auth/verify-pin", json={"pin": "1111"}, headers=h).status_code == 401, "PIN must be unchanged"

    assert client.post("/auth/set-pin", json={"pin": "1111", "current_pin": "4321"}, headers=h).status_code == 200
    assert client.post("/auth/verify-pin", json={"pin": "1111"}, headers=h).status_code == 200


def test_lockout_survives_a_new_session(client):
    """Getting a fresh session must not hand out fresh PIN guesses."""
    token = _register(client, "persistent")
    csrf = _csrf(client)
    client.post("/auth/set-pin", json={"pin": "4321"}, headers=_headers(token, csrf))
    for _ in range(5):
        client.post("/auth/verify-pin", json={"pin": "0000"}, headers=_headers(token, csrf))

    fresh = _stolen_session("persistent")  # a new session that is not a password login
    r = client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(fresh, csrf))
    assert r.status_code == 401, "PIN stays locked until a full re-authentication resets it"


def test_parallel_guesses_cannot_exceed_the_limit(tmp_path, monkeypatch, client):
    """Concurrent wrong guesses are counted atomically."""
    import asyncio
    import httpx
    from app.main import app

    token = _register(client, "racer")
    csrf = _csrf(client)
    client.post("/auth/set-pin", json={"pin": "4321"}, headers=_headers(token, csrf))

    async def burst():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver",
                                     cookies=dict(client.cookies)) as ac:
            guesses = [f"{i:04d}" for i in range(20) if f"{i:04d}" != "4321"]
            return await asyncio.gather(*[
                ac.post("/auth/verify-pin", json={"pin": g}, headers=_headers(token, csrf))
                for g in guesses
            ])

    asyncio.run(burst())
    import sqlite3, os
    conn = sqlite3.connect(os.environ["DB_PATH"])
    count = conn.execute("SELECT pin_failed_attempts FROM users WHERE name='racer'").fetchone()[0]
    conn.close()
    assert count >= 5
    fresh = _stolen_session("racer")
    assert client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(fresh, csrf)).status_code == 401


def test_lockout_expires_so_nobody_can_be_locked_out_forever(client):
    from freezegun import freeze_time
    with freeze_time("2026-10-10 12:00:00") as clock:
        token = _register(client, "expiring")
        csrf = _csrf(client)
        client.post("/auth/set-pin", json={"pin": "4321"}, headers=_headers(token, csrf))
        for _ in range(5):
            client.post("/auth/verify-pin", json={"pin": "0000"}, headers=_headers(token, csrf))

        clock.move_to("2026-10-10 12:10:00")
        t2 = _stolen_session("expiring")
        assert client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(t2, csrf)).status_code == 401

        clock.move_to("2026-10-10 12:16:00")
        t3 = _stolen_session("expiring")
        assert client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(t3, csrf)).status_code == 200


def test_parallel_guesses_are_hard_capped(client):
    """At most MAX_PIN_ATTEMPTS guesses are ever evaluated, however many arrive at once."""
    import asyncio, httpx
    from app.main import app
    from app.auth import service as auth_service_mod

    evaluated = []
    real = auth_service_mod.verify_stored_pin
    auth_service_mod.verify_stored_pin = lambda stored, pin: (evaluated.append(pin), real(stored, pin))[1]
    try:
        token = _register(client, "capped")
        csrf = _csrf(client)
        client.post("/auth/set-pin", json={"pin": "4321"}, headers=_headers(token, csrf))

        async def burst():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver",
                                         cookies=dict(client.cookies)) as ac:
                await asyncio.gather(*[ac.post("/auth/verify-pin", json={"pin": f"{i:04d}"},
                                               headers=_headers(token, csrf)) for i in range(30)])
        asyncio.run(burst())
    finally:
        auth_service_mod.verify_stored_pin = real
    assert len(evaluated) <= 5, f"{len(evaluated)} guesses were evaluated"


def test_lockouts_escalate_until_a_correct_pin(client):
    """5 guesses per fixed window would still crack a 4-digit PIN in weeks; windows must grow."""
    from freezegun import freeze_time
    with freeze_time("2026-10-10 00:00:00") as clock:
        name = "escalate"
        csrf = _csrf(client)
        tok = _register(client, name)
        client.post("/auth/set-pin", json={"pin": "4321"}, headers=_headers(tok, csrf))

        def fail_five():
            t = _stolen_session(name)
            for _ in range(5):
                client.post("/auth/verify-pin", json={"pin": "0000"}, headers=_headers(t, csrf))

        def correct_pin_works():
            t = _stolen_session(name)
            return client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(t, csrf)).status_code == 200

        fail_five()                                   # lockout 1: 15 min
        clock.tick(16 * 60); fail_five()              # lockout 2: 30 min
        clock.tick(20 * 60); assert not correct_pin_works(), "second lockout must last longer than the first"
        clock.tick(11 * 60); assert correct_pin_works()
        fail_five()                                   # escalation was reset by the correct PIN: back to 15 min
        clock.tick(16 * 60); assert correct_pin_works()


def test_interrupted_lockout_still_expires(client):
    """If a crash left attempts exhausted but no lock time, the lock must heal and expire, not stick forever."""
    import os, sqlite3
    from freezegun import freeze_time
    with freeze_time("2026-10-10 00:00:00") as clock:
        csrf = _csrf(client)
        tok = _register(client, "crashed")
        client.post("/auth/set-pin", json={"pin": "4321"}, headers=_headers(tok, csrf))
        conn = sqlite3.connect(os.environ["DB_PATH"])
        conn.execute("UPDATE users SET pin_failed_attempts = 5, pin_locked_until = NULL WHERE name = 'crashed'")
        conn.commit(); conn.close()

        assert client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(tok, csrf)).status_code == 401
        clock.tick(16 * 60)
        fresh = _stolen_session("crashed")  # the healed lockout revoked the old session
        assert client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(fresh, csrf)).status_code == 200


def test_healed_lockout_is_a_full_lockout(client):
    """The repair path must revoke sessions and escalate, not just set a short timer."""
    import os, sqlite3
    csrf = _csrf(client)
    tok = _register(client, "healfull")
    client.post("/auth/set-pin", json={"pin": "4321"}, headers=_headers(tok, csrf))
    conn = sqlite3.connect(os.environ["DB_PATH"])
    conn.execute("UPDATE users SET pin_failed_attempts = 5, pin_locked_until = NULL, pin_lockouts = 2 WHERE name = 'healfull'")
    conn.commit()

    client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(tok, csrf))
    assert client.get("/auth/me", headers=_headers(tok, csrf)).status_code == 401, "sessions must be revoked"
    lockouts, until = conn.execute("SELECT pin_lockouts, pin_locked_until FROM users WHERE name='healfull'").fetchone()
    conn.close()
    assert lockouts == 3 and until is not None, "healed lockout must escalate (3rd lockout = 1h)"



def test_full_password_login_resets_the_pin_lockout(client):
    """design.md T5: proving identity with the password clears the PIN lock."""
    from tests.conftest import TEST_PASSWORD
    token = _register(client, "reset-by-login")
    csrf = _csrf(client)
    client.post("/auth/set-pin", json={"pin": "4321"}, headers=_headers(token, csrf))
    for _ in range(5):
        client.post("/auth/verify-pin", json={"pin": "0000"}, headers=_headers(token, csrf))
    fresh = client.post("/auth/login", json={"name": "reset-by-login", "password": TEST_PASSWORD}).json()["token"]
    assert client.post("/auth/verify-pin", json={"pin": "4321"}, headers=_headers(fresh, csrf)).status_code == 200
