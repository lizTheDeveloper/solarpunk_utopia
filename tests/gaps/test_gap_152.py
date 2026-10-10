"""GAP-152: _secure_wipe swallows exceptions and reports clean success.

Acceptance: force the critical `DELETE FROM user_keys` (or another
category's delete) to raise, call _secure_wipe, and assert the wipe is
NOT reported as a clean success: the failed category is named in
data_types_not_wiped and recovery_possible is False. A person under
duress must be told exactly which data categories were NOT wiped.
"""
import base64
import os
import sqlite3

import pytest
from datetime import datetime as _dt
from app.auth.models import User as _User

import app.services.panic_service as panic_service_module
from app.services.panic_service import PanicService


def _make_panic_db(tmp_path, messages_columns="sender_id TEXT, recipient_id TEXT"):
    """Panic tables + a stored private key + one message row."""
    db_path = str(tmp_path / "panic.db")
    PanicService(db_path=db_path)  # creates the panic tables

    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_keys (
            user_id TEXT PRIMARY KEY,
            public_key TEXT,
            private_key TEXT
        )
    """)
    conn.execute(
        "INSERT OR REPLACE INTO user_keys (user_id, public_key, private_key) "
        "VALUES ('u1', 'pub', ?)",
        (base64.b64encode(b"ed25519-secret-bytes").decode(),),
    )
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS messages (id TEXT, {messages_columns})"
    )
    conn.execute("INSERT INTO messages (id) VALUES ('m1')")
    conn.commit()
    conn.close()
    return db_path


def _boom_on(monkeypatch, needle, error):
    """Make every sqlite3 cursor raise `error` on statements containing `needle`."""
    real_connect = sqlite3.connect

    class BoomCursor:
        def __init__(self, real):
            self._real = real

        def execute(self, sql, *args, **kwargs):
            if needle in " ".join(str(sql).split()).upper():
                raise error
            return self._real.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._real, name)

    class BoomConnection:
        def __init__(self, real):
            self._real = real

        def cursor(self):
            return BoomCursor(self._real.cursor())

        def __getattr__(self, name):
            return getattr(self._real, name)

    def fake_connect(*args, **kwargs):
        return BoomConnection(real_connect(*args, **kwargs))

    monkeypatch.setattr(panic_service_module.sqlite3, "connect", fake_connect)


def test_failed_private_key_wipe_is_not_reported_as_success(tmp_path, monkeypatch):
    """A failed critical key delete must not yield a clean-success WipeLog."""
    db_path = _make_panic_db(tmp_path)
    _boom_on(
        monkeypatch,
        "DELETE FROM USER_KEYS",
        sqlite3.OperationalError("no such column: user_keys.private_key"),
    )

    service = PanicService(db_path=db_path)
    wipe_log = service._secure_wipe("u1", "manual")

    assert "private_keys" in wipe_log.data_types_not_wiped
    assert "private_keys" not in wipe_log.data_types_wiped
    assert wipe_log.recovery_possible is False, (
        "a wipe whose critical delete failed must not claim clean success"
    )

    # Honest end-state check: the key really is still on disk
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT private_key FROM user_keys WHERE user_id = 'u1'"
    ).fetchone()
    conn.close()
    assert row is not None and row[0]


def test_partial_wipe_reports_exactly_what_was_not_wiped(tmp_path):
    """OperationalError other than 'no such table' (e.g. 'no such column')
    must be reported for that category, while the rest of the wipe proceeds."""
    # messages table exists but lacks sender_id/recipient_id -> the real
    # DELETE fails with 'no such column'
    db_path = _make_panic_db(tmp_path, messages_columns="id2 TEXT")

    service = PanicService(db_path=db_path)
    wipe_log = service._secure_wipe("u1", "quick_wipe")

    assert "private_keys" in wipe_log.data_types_wiped
    assert "messages" in wipe_log.data_types_not_wiped
    assert "messages" not in wipe_log.data_types_wiped
    # Best-effort: the remaining categories were still wiped
    assert "vouches" in wipe_log.data_types_wiped
    assert "cell_membership" in wipe_log.data_types_wiped
    assert wipe_log.recovery_possible is False


def test_clean_wipe_still_reports_success(tmp_path):
    """Regression guard: a fully successful wipe is still reported as clean."""
    db_path = _make_panic_db(tmp_path)

    service = PanicService(db_path=db_path)
    wipe_log = service._secure_wipe("u1", "quick_wipe")

    assert wipe_log.data_types_not_wiped == []
    assert "private_keys" in wipe_log.data_types_wiped
    assert "messages" in wipe_log.data_types_wiped
    assert wipe_log.recovery_possible is True

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT private_key FROM user_keys WHERE user_id = 'u1'"
    ).fetchone()
    conn.close()
    assert row is None, "private key must actually be deleted on a clean wipe"


def test_quick_wipe_endpoint_reports_partial_wipe(tmp_path, monkeypatch):
    """The API must tell the user exactly what was NOT wiped."""
    db_path = _make_panic_db(tmp_path)
    _boom_on(
        monkeypatch,
        "DELETE FROM USER_KEYS",
        sqlite3.OperationalError("disk I/O error"),
    )
    monkeypatch.setenv("PANIC_DB_PATH", db_path)
    os.makedirs("data", exist_ok=True)

    from fastapi.testclient import TestClient

    from app.auth.middleware import get_current_user
    from app.main import app as fastapi_app

    fastapi_app.dependency_overrides[get_current_user] = lambda: _User(id="u1", name="u1", created_at=_dt.now())
    try:
        client = TestClient(fastapi_app)
        token = client.post("/auth/csrf-token")
        headers = {"X-CSRF-Token": token.json()["csrf_token"]}

        r = client.post(
            "/api/panic/quick-wipe/trigger", json={"confirmed": True}, headers=headers
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["success"] is False, (
            "a wipe whose critical delete failed must not claim full success"
        )
        assert body["not_wiped"] == ["private_keys"]
        assert body["recovery_possible"] is False
    finally:
        fastapi_app.dependency_overrides.clear()
