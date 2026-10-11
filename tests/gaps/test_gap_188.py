"""GAP-188: Algorithmic transparency must act on the authenticated caller.

- Anonymous callers get 401 on the user-specific and mutating endpoints.
- A user may only read or update their OWN transparency preferences
  (403 for someone else's user_id).
- Creating weights records the authenticated steward as created_by, not a
  client-supplied user_id.
- A match explanation is formatted with the CALLER's preferences, not a
  client-supplied user_id query param.
"""
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.algorithmic_transparency import router as transparency_router
from app.services.web_of_trust_service import WebOfTrustService

from .helpers import seed_app_db


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    db_path = tmp_path / "data" / "gap188.db"
    tokens = seed_app_db(
        str(db_path),
        cell_id="cell-1",
        members=("user-a", "user-b"),
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DB_PATH", str(db_path))
    app = FastAPI()
    app.include_router(transparency_router)
    return TestClient(app, raise_server_exceptions=False), tokens, str(db_path)


def test_update_preferences_anonymous_401(client):
    c, _, _ = client
    r = c.put("/transparency/preferences/user-b", json={"detail_level": "minimal"})
    assert r.status_code == 401


def test_create_weights_anonymous_401(client):
    c, _, _ = client
    r = c.post(
        "/transparency/weights",
        json={
            "category_weight": 0.4, "location_weight": 0.3,
            "time_weight": 0.2, "quantity_weight": 0.1, "name": "baseline",
        },
    )
    assert r.status_code == 401


def test_update_other_users_preferences_403(client):
    c, tokens, _ = client
    r = c.put(
        "/transparency/preferences/user-b",
        json={"detail_level": "minimal"},
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403


def test_read_other_users_preferences_403(client):
    c, tokens, _ = client
    r = c.get(
        "/transparency/preferences/user-b",
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403


def test_own_preferences_work(client):
    c, tokens, _ = client
    r = c.get(
        "/transparency/preferences/user-a",
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 200, r.text

    r = c.put(
        "/transparency/preferences/user-a",
        json={"detail_level": "minimal"},
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["detail_level"] == "minimal"


def test_create_weights_records_caller_as_creator(client, monkeypatch):
    """created_by must be the authenticated steward, not client input."""
    c, tokens, _ = client
    monkeypatch.setattr(
        WebOfTrustService,
        "compute_trust_score",
        lambda self, user_id, force_recompute=False: type(
            "T", (), {"computed_trust": 0.95}
        )(),
    )
    r = c.post(
        "/transparency/weights",
        json={
            "category_weight": 0.4, "location_weight": 0.3,
            "time_weight": 0.2, "quantity_weight": 0.1, "name": "baseline",
        },
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["created_by"] == "user-a"


def test_match_explanation_uses_caller_preferences(client):
    """A client-supplied user_id must not let someone else's prefs apply."""
    c, tokens, db_path = client
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(db_path)
    # user-a opted OUT of the score breakdown; user-b opted in.
    conn.execute(
        """INSERT INTO transparency_preferences
           (user_id, detail_level, show_score_breakdown, show_weights,
            show_rejection_reasons, receive_bias_reports, created_at, updated_at)
           VALUES ('user-a', 'medium', 0, 0, 0, 1, ?, ?)""",
        (now, now),
    )
    conn.execute(
        """INSERT INTO transparency_preferences
           (user_id, detail_level, show_score_breakdown, show_weights,
            show_rejection_reasons, receive_bias_reports, created_at, updated_at)
           VALUES ('user-b', 'medium', 1, 1, 0, 1, ?, ?)""",
        (now, now),
    )
    conn.execute(
        """INSERT INTO match_explanations
           (id, match_id, category_score, location_score, time_score,
            quantity_score, total_score, category_weight, location_weight,
            time_weight, quantity_weight, explanation_text, created_at)
           VALUES ('e1', 'm1', 0.9, 0.8, 0.7, 0.6, 0.75, 0.4, 0.3, 0.2, 0.1,
                   'Good match', ?)""",
        (now,),
    )
    conn.commit()
    conn.close()

    # user-a asks for the explanation, spoofing user-b's (opted-in) prefs.
    r = c.get(
        "/transparency/matches/m1/explanation",
        params={"user_id": "user-b"},
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["explanation_text"] is not None
    # user-a's own preference is show_score_breakdown=False, so the
    # breakdown must be absent no matter what user_id the client sends.
    assert body["category_score"] is None
    assert body["category_weight"] is None
