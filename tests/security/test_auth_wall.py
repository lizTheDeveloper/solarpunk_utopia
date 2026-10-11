"""
Auth wall: every route refuses anonymous callers unless it is on the reviewed
allowlist below, with a reason.

This app serves people at risk (sanctuary, care outreach, panic/duress). Before
this test, ~150 routes depended on the OPTIONAL get_current_user as if it were
required and ~80 had no auth at all, so anonymous callers could read safe-house
listings, care assignments and panic status. Adding a route now means either
protecting it or adding it here with a justification a reviewer can see.
"""
import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

PUBLIC = {
    # liveness / ops
    ("GET", "/"), ("GET", "/health"), ("GET", "/ready"), ("GET", "/live"), ("GET", "/metrics"),
    ("GET", "/node/info"),
    ("GET", "/node/config/status"),             # first-run screen runs before anyone can log in
    ("POST", "/node/config"),                   # first-run only; loopback or NODE_SETUP_TOKEN (tested below)
    # getting an account
    ("POST", "/auth/register"), ("POST", "/auth/login"), ("POST", "/auth/csrf-token"),
    ("GET", "/auth/me"),                        # answers 401 itself when anonymous
    ("POST", "/api/panic/seed-phrase/recover"), # recovery is for people who cannot log in
    ("GET", "/onboarding/event/code/{invite_code}"),  # preview an invite before signing up
    # non-personal reference information
    ("GET", "/api/security/explain/{feature}"), ("GET", "/api/security/limitations"),
    ("GET", "/api/security/verify"), ("GET", "/api/security/health"),
    ("GET", "/vouch/thresholds"),
    ("GET", "/api/language-justice/supported"), ("GET", "/api/language-justice/translations/{language_code}"),
    ("GET", "/api/mycelial-strike/health"), ("GET", "/api/fork-rights/health"), ("GET", "/api/mourning/health"),
    # a fridge is on the street; reading it creates no record about anyone
    ("GET", "/api/fridges"), ("GET", "/api/fridges/{fridge_id}"),
}
# Node-to-node DTN sync: callers are peers, not users. Peer authentication is GAP-164.
PEER = re.compile(r"^/sync/")
# Operator maintenance: protected by require_admin_key instead of a user session.
ADMIN = re.compile(r"/admin/")


def _norm(path):
    return path.rstrip("/") or "/"


@pytest.fixture(scope="module")
def client():
    from app.main import app
    c = TestClient(app, raise_server_exceptions=False)
    return app, c, {"X-CSRF-Token": c.post("/auth/csrf-token").json()["csrf_token"]}


def _routes(app):
    for r in app.routes:
        if isinstance(r, APIRoute):
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                yield m, r.path


def test_every_non_public_route_rejects_anonymous_callers(client):
    app, c, csrf = client
    leaks = []
    for method, path in _routes(app):
        if (method, _norm(path)) in PUBLIC or PEER.match(path):
            continue
        concrete = re.sub(r"\{[^}]+\}", "probe", path)
        status = c.request(method, concrete, json={}, headers=csrf).status_code
        expected = (401, 403, 503) if ADMIN.search(path) else (401,)  # 503: admin key not configured (fails closed)
        if status not in expected:
            leaks.append(f"{method} {path} -> {status}")
    assert not leaks, "routes reachable without login:\n" + "\n".join(leaks)


def test_allowlist_has_no_stale_entries(client):
    app, _, _ = client
    live = {(m, _norm(p)) for m, p in _routes(app)}
    assert PUBLIC <= live, f"allowlisted routes that no longer exist: {PUBLIC - live}"


def _fake_service(monkeypatch, configured):
    from app.api import node_config
    created = []
    svc = type("S", (), {"is_configured": lambda self: configured,
                         "create_config": lambda self, cfg: (created.append(cfg), cfg)[1]})()
    monkeypatch.setattr(node_config, "get_node_config_service", lambda: svc)
    return created


VALID = {"mesh_name": "riverside"}


def test_first_run_setup_refuses_remote_and_proxied_callers(client, monkeypatch):
    """Nobody but the operator can claim a freshly deployed node."""
    created = _fake_service(monkeypatch, configured=False)
    monkeypatch.delenv("NODE_SETUP_TOKEN", raising=False)
    app, c, csrf = client
    assert c.post("/node/config", json=VALID, headers=csrf).status_code == 403  # TestClient is not loopback
    monkeypatch.setenv("NODE_SETUP_TOKEN", "operator-secret")
    assert c.post("/node/config", json=VALID, headers={**csrf, "X-Setup-Token": "wrong"}).status_code == 403
    assert created == []


def test_first_run_setup_accepts_the_operator_token(client, monkeypatch):
    created = _fake_service(monkeypatch, configured=False)
    monkeypatch.setenv("NODE_SETUP_TOKEN", "operator-secret")
    app, c, csrf = client
    r = c.post("/node/config", json=VALID, headers={**csrf, "X-Setup-Token": "operator-secret"})
    assert r.status_code == 200, r.text
    assert len(created) == 1


def test_loopback_behind_a_proxy_is_not_trusted(monkeypatch):
    """A reverse proxy on the same machine makes remote requests arrive from 127.0.0.1."""
    import pytest as _pt
    from fastapi import HTTPException
    from starlette.requests import Request
    from app.api.node_config import _first_run_setup_allowed
    monkeypatch.delenv("NODE_SETUP_TOKEN", raising=False)
    def req(headers):
        return Request({"type": "http", "client": ("127.0.0.1", 5000),
                        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]})
    _first_run_setup_allowed(req({}))  # direct loopback: allowed
    with _pt.raises(HTTPException) as e:
        _first_run_setup_allowed(req({"X-Forwarded-For": "203.0.113.9"}))
    assert e.value.status_code == 403


def test_setup_is_refused_once_configured(client, monkeypatch):
    created = _fake_service(monkeypatch, configured=True)
    monkeypatch.setenv("NODE_SETUP_TOKEN", "operator-secret")
    app, c, csrf = client
    r = c.post("/node/config", json=VALID, headers={**csrf, "X-Setup-Token": "operator-secret"})
    assert r.status_code == 400
    assert created == []
