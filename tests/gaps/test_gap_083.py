"""GAP-083: Auth Cookie Not Secure in Production.

The /auth/csrf-token endpoint sets the csrf_token cookie. In production
(behind HTTPS) that cookie MUST carry the Secure attribute; in dev it must
not (otherwise local HTTP development breaks). The flag is driven by the
COOKIE_SECURE environment variable / cookie_secure settings field.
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


def _fresh_settings(monkeypatch, cookie_secure_env):
    """Rebuild the app settings singleton as the environment dictates."""
    from app import config

    if cookie_secure_env is None:
        monkeypatch.delenv("COOKIE_SECURE", raising=False)
    else:
        monkeypatch.setenv("COOKIE_SECURE", cookie_secure_env)

    fresh = config.Settings(_env_file=None)
    import app.api.auth as auth_api

    monkeypatch.setattr(auth_api, "settings", fresh)
    return fresh


def test_csrf_cookie_is_secure_in_production(client, monkeypatch):
    """With COOKIE_SECURE=true the csrf_token cookie must carry `Secure`."""
    _fresh_settings(monkeypatch, "true")

    cookie = _csrf_cookie_header(client)
    assert "secure" in cookie.lower(), (
        f"csrf_token cookie missing Secure attribute in production mode: {cookie}"
    )


def test_csrf_cookie_is_not_secure_in_dev(client, monkeypatch):
    """With COOKIE_SECURE unset the cookie must NOT carry `Secure` (dev over HTTP)."""
    _fresh_settings(monkeypatch, None)

    cookie = _csrf_cookie_header(client)
    assert "secure" not in cookie.lower(), (
        f"csrf_token cookie must not be Secure in dev mode: {cookie}"
    )
