"""GAP-174: Auth Cookie Not Secure in Production.

The csrf_token cookie set by POST /auth/csrf-token must carry the Secure
attribute when the production flag is enabled via the environment
(COOKIE_SECURE=true) and must NOT carry it when the flag is unset (dev
over plain HTTP). Driven through the FastAPI app with TestClient.

Note: same root cause as GAP-083 (hardcoded secure=False in
app/api/auth.py); this test pins the environment-variable path.
"""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from app.main import app

    return TestClient(app)


def _csrf_cookie_header(client: TestClient) -> str:
    resp = client.post("/auth/csrf-token")
    assert resp.status_code == 200, resp.text
    for cookie_header in resp.headers.get_list("set-cookie"):
        if cookie_header.lower().startswith("csrf_token="):
            return cookie_header
    raise AssertionError("no csrf_token Set-Cookie header in response")


def _apply_env(monkeypatch, value):
    """Rebuild the settings singleton exactly as the environment dictates."""
    from app import config

    if value is None:
        monkeypatch.delenv("COOKIE_SECURE", raising=False)
    else:
        monkeypatch.setenv("COOKIE_SECURE", value)

    fresh = config.Settings(_env_file=None)
    import app.api.auth as auth_api

    monkeypatch.setattr(auth_api, "settings", fresh)


def test_cookie_secure_with_env_override(client, monkeypatch):
    """COOKIE_SECURE=true -> Set-Cookie for csrf_token contains 'Secure'."""
    _apply_env(monkeypatch, "true")

    cookie = _csrf_cookie_header(client)
    assert "secure" in cookie.lower(), (
        f"expected Secure attribute with COOKIE_SECURE=true: {cookie}"
    )


def test_cookie_not_secure_when_flag_unset(client, monkeypatch):
    """COOKIE_SECURE unset -> no 'Secure' attribute (dev behavior unchanged)."""
    _apply_env(monkeypatch, None)

    cookie = _csrf_cookie_header(client)
    assert "secure" not in cookie.lower(), (
        f"Secure attribute must be absent without the flag: {cookie}"
    )
