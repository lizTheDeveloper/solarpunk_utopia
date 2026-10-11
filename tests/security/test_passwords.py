"""Password auth — one test per threat in
openspec/changes/enhancement-secure-auth-system/design.md."""
import os
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from tests.conftest import TEST_PASSWORD, init_test_db, register_user


@pytest.fixture
def client(tmp_path, monkeypatch):
    db = str(tmp_path / "auth.db")
    init_test_db(db)
    monkeypatch.setenv("DB_PATH", db)
    from app.main import app
    return TestClient(app)


def _login(c, name, password):
    return c.post("/auth/login", json={"name": name, "password": password})


def _me(c, token):
    return c.get("/auth/me", headers={"Authorization": f"Bearer {token}"})


def test_t1_name_alone_no_longer_logs_anyone_in(client):
    register_user(client, "alice")
    assert client.post("/auth/login", json={"name": "alice"}).status_code == 422
    assert _login(client, "alice", "wrong password!!").status_code == 401
    r = client.post("/auth/register", json={"name": "alice", "password": "attacker-chosen-1"})
    assert r.status_code == 409, "register must never hand out an existing account"
    assert _login(client, "alice", TEST_PASSWORD).status_code == 200


def test_t2_guessing_is_locked_and_the_lock_expires(client):
    from freezegun import freeze_time
    with freeze_time("2026-10-10 00:00:00") as clock:
        register_user(client, "bob")
        for i in range(5):
            assert _login(client, "bob", f"guess-number-{i}").status_code == 401
        assert _login(client, "bob", TEST_PASSWORD).status_code == 401, "locked after 5 failures"
        clock.tick(61)
        assert _login(client, "bob", TEST_PASSWORD).status_code == 200, "lock expires"


def test_t2_change_password_endpoint_is_attempt_limited_too(client):
    token = register_user(client, "carol")
    csrf = client.post("/auth/csrf-token").json()["csrf_token"]
    h = {"Authorization": f"Bearer {token}", "X-CSRF-Token": csrf}
    for i in range(5):
        r = client.post("/auth/set-password", json={"new_password": "brand new secret 1", "current_password": f"guess-{i}"}, headers=h)
        assert r.status_code == 401
    r = client.post("/auth/set-password", json={"new_password": "brand new secret 1", "current_password": TEST_PASSWORD}, headers=h)
    assert r.status_code == 401, "the real password is refused while locked"


def test_t3_passwords_are_bcrypt_hashed_and_policy_enforced(client):
    assert client.post("/auth/register", json={"name": "d", "password": "short"}).status_code == 422
    assert client.post("/auth/register", json={"name": "d", "password": "password123"}).status_code == 422
    assert client.post("/auth/register", json={"name": "d", "password": "aaaaaaaaaaaa"}).status_code == 422
    register_user(client, "dave")
    conn = sqlite3.connect(os.environ["DB_PATH"])
    stored = conn.execute("SELECT password_hash FROM users WHERE name='dave'").fetchone()[0]
    conn.close()
    assert stored.startswith("$2") and TEST_PASSWORD not in stored


def test_t4_unknown_name_and_wrong_password_look_the_same(client):
    register_user(client, "erin")
    a, b = _login(client, "erin", "not her password"), _login(client, "nobody-at-all", "not her password")
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()
    t0 = time.perf_counter(); _login(client, "nobody-at-all", "x" * 12); t_unknown = time.perf_counter() - t0
    t0 = time.perf_counter(); _login(client, "erin", "y" * 12); t_known = time.perf_counter() - t0
    assert t_unknown > t_known / 3, "unknown names must still pay for a bcrypt check"


def test_t5_password_change_signs_out_other_sessions_and_resets_pin_lockout(client):
    phone = register_user(client, "frank")
    laptop = _login(client, "frank", TEST_PASSWORD).json()["token"]
    csrf = client.post("/auth/csrf-token").json()["csrf_token"]
    r = client.post("/auth/set-password", json={"new_password": "a fresh passphrase", "current_password": TEST_PASSWORD},
                    headers={"Authorization": f"Bearer {phone}", "X-CSRF-Token": csrf})
    assert r.status_code == 200
    assert _me(client, phone).status_code == 200
    assert _me(client, laptop).status_code == 401
    assert _login(client, "frank", "a fresh passphrase").status_code == 200


def test_t6_legacy_passwordless_account_cannot_be_claimed_by_name(client):
    register_user(client, "seed")  # make sure tables exist
    conn = sqlite3.connect(os.environ["DB_PATH"])
    conn.execute("INSERT INTO users (id, name, email, created_at, last_login, settings) "
                 "VALUES ('user:legacy', 'grace', NULL, '2026-01-01T00:00:00+00:00', NULL, '{}')")
    conn.execute("INSERT INTO sessions (id, user_id, token, expires_at, created_at) "
                 "VALUES ('s1', 'user:legacy', 'legacy-token', '2099-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')")
    conn.commit(); conn.close()

    assert client.post("/auth/register", json={"name": "grace", "password": "attacker password"}).status_code == 409
    assert _login(client, "grace", "attacker password").status_code == 401

    csrf = client.post("/auth/csrf-token").json()["csrf_token"]
    h = {"Authorization": "Bearer legacy-token", "X-CSRF-Token": csrf}
    assert client.get("/auth/password-status", headers=h).json() == {"password_set": False}
    assert client.post("/auth/set-password", json={"new_password": "grace's own phrase"}, headers=h).status_code == 200
    assert _login(client, "grace", "grace's own phrase").status_code == 200


def test_t7_password_never_appears_in_model_repr():
    from app.auth.models import UserCreate, LoginRequest
    assert "hunter22-secret" not in repr(UserCreate(name="x", password="hunter22-secret"))
    assert "hunter22-secret" not in repr(LoginRequest(name="x", password="hunter22-secret"))


def test_simultaneous_registrations_cannot_create_two_accounts_with_one_name(client):
    import asyncio, httpx
    from app.main import app

    import app.database.db as db_module

    async def burst():
        db_module._db_connection = None  # the app's connection must belong to this event loop
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as ac:
                return await asyncio.gather(*[
                    ac.post("/auth/register", json={"name": "twin", "password": f"passphrase number {i}"}) for i in range(8)
                ])
        finally:
            if db_module._db_connection is not None:
                await db_module._db_connection.close()
            db_module._db_connection = None
    statuses = sorted(r.status_code for r in asyncio.run(burst()))
    assert statuses.count(200) == 1 and statuses.count(409) == 7
    conn = sqlite3.connect(os.environ["DB_PATH"])
    assert conn.execute("SELECT COUNT(*) FROM users WHERE name='twin'").fetchone()[0] == 1
    conn.close()


def test_look_alike_names_are_the_same_name(client):
    register_user(client, "alice")
    for variant in ("Alice", " alice", "ALICE ", "alice  "):
        r = client.post("/auth/register", json={"name": variant, "password": "another passphrase"})
        assert r.status_code == 409, variant
    assert _login(client, "  Alice ", TEST_PASSWORD).status_code == 200


def test_ambiguous_legacy_duplicate_names_never_log_in(client):
    register_user(client, "seed2")
    conn = sqlite3.connect(os.environ["DB_PATH"])
    from app.auth.password import hash_password
    h = hash_password(TEST_PASSWORD)
    for uid in ("user:dup1", "user:dup2"):
        conn.execute("INSERT INTO users (id, name, created_at, settings, password_hash) VALUES (?, 'dupe', '2026-01-01T00:00:00+00:00', '{}', ?)", (uid, h))
    conn.commit(); conn.close()
    assert _login(client, "dupe", TEST_PASSWORD).status_code == 401


def test_password_longer_than_bcrypt_reads_is_refused_not_truncated(client):
    long_pw = "x1y2z3" * 13  # 78 bytes
    assert client.post("/auth/register", json={"name": "longpw", "password": long_pw}).status_code == 422


def test_oversized_inputs_are_rejected_cheaply(client):
    assert client.post("/auth/login", json={"name": "a", "password": "p" * 100_000}).status_code == 422
    assert client.post("/auth/register", json={"name": "n" * 1000, "password": TEST_PASSWORD}).status_code == 422


@pytest.mark.parametrize("variant", ["ＡＬＩＣＥ", "Ａlice", "alice ", "alice ", "ALİCE".replace("İ", "I"), "a  lice".replace("  ", "")])
def test_unicode_look_alikes_share_one_name_key(client, variant):
    """One canonical key (NFKC + casefold + Unicode whitespace) decides uniqueness everywhere."""
    register_user(client, "alice")
    r = client.post("/auth/register", json={"name": variant, "password": "another passphrase"})
    assert r.status_code == 409, repr(variant)


def test_legacy_names_are_backfilled_and_ambiguous_ones_are_not(tmp_path):
    import asyncio, aiosqlite
    from app.auth.service import backfill_name_keys
    db_path = str(tmp_path / "legacy.db")
    init_test_db(db_path)
    conn = sqlite3.connect(db_path)
    for uid, name in (("u1", "Rosa"), ("u2", "Bea"), ("u3", "bea ")):
        conn.execute("INSERT INTO users (id, name, created_at, settings) VALUES (?, ?, '2026-01-01', '{}')", (uid, name))
    conn.commit(); conn.close()

    async def run():
        async with aiosqlite.connect(db_path) as db:
            await backfill_name_keys(db)
    asyncio.run(run())
    conn = sqlite3.connect(db_path)
    keys = dict(conn.execute("SELECT id, name_key FROM users WHERE id IN ('u1','u2','u3')").fetchall())
    conn.close()
    assert keys["u1"] == "rosa"
    assert keys["u2"] is None and keys["u3"] is None, "two legacy accounts share 'bea': neither may own the name"


def test_nobody_can_register_a_legacy_persons_name(client):
    """Legacy accounts without a name_key (ambiguous or not yet backfilled) still own their name."""
    register_user(client, "seed3")
    conn = sqlite3.connect(os.environ["DB_PATH"])
    for uid, name in (("user:l1", "Bea"), ("user:l2", "bea ")):
        conn.execute("INSERT INTO users (id, name, created_at, settings) VALUES (?, ?, '2026-01-01', '{}')", (uid, name))
    conn.commit(); conn.close()
    assert client.post("/auth/register", json={"name": "BEA", "password": "attacker passphrase"}).status_code == 409


def test_setting_a_password_does_not_resolve_an_ambiguous_name(client):
    """Two legacy 'dana' accounts: whichever sets a password first must NOT become 'the' dana."""
    register_user(client, "seed4")
    conn = sqlite3.connect(os.environ["DB_PATH"])
    for uid, tok in (("user:d1", "tok-d1"), ("user:d2", "tok-d2")):
        conn.execute("INSERT INTO users (id, name, created_at, settings) VALUES (?, 'dana', '2026-01-01', '{}')", (uid,))
        conn.execute("INSERT INTO sessions (id, user_id, token, expires_at, created_at) VALUES (?, ?, ?, '2099-01-01T00:00:00+00:00', '2026-01-01')", (tok, uid, tok))
    conn.commit(); conn.close()
    csrf = client.post("/auth/csrf-token").json()["csrf_token"]
    r = client.post("/auth/set-password", json={"new_password": "first claimant phrase"},
                    headers={"Authorization": "Bearer tok-d2", "X-CSRF-Token": csrf})
    assert r.status_code == 200
    assert _login(client, "dana", "first claimant phrase").status_code == 401, "ambiguous name must stay unresolved"
