"""require_steward must actually evaluate trust (it used to crash with a TypeError -> 500)."""
from datetime import datetime
from unittest.mock import Mock

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth import middleware
from app.auth.models import User


def _client(trust: float, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # get_vouch_repo opens data/solarpunk.db relative to cwd
    (tmp_path / "data").mkdir()
    app = FastAPI()

    @app.get("/steward-only")
    async def steward_only(user: User = Depends(middleware.require_steward)):
        return {"ok": user.id}

    app.dependency_overrides[middleware.require_auth] = lambda: User(id="u1", name="u1", created_at=datetime.now())
    monkeypatch.setattr(middleware.WebOfTrustService, "compute_trust_score",
                        lambda self, uid: Mock(computed_trust=trust))
    return TestClient(app)


def test_get_vouch_repo_constructs():
    # Regression: VouchRepository(db_path=...) raised TypeError on every steward request
    import inspect
    src = inspect.getsource(middleware.get_vouch_repo)
    assert "db_path=" not in src


def test_low_trust_user_is_refused_with_403(monkeypatch, tmp_path):
    r = _client(0.3, monkeypatch, tmp_path).get("/steward-only")
    assert r.status_code == 403


def test_steward_is_allowed(monkeypatch, tmp_path):
    r = _client(0.95, monkeypatch, tmp_path).get("/steward-only")
    assert r.status_code == 200 and r.json() == {"ok": "u1"}
