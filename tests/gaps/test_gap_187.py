"""GAP-187: Care outreach must be authenticated AND volunteer-authorized.

This API serves people at risk, so the authorization rules are:

- Anonymous callers get 401 on every endpoint.
- Only REGISTERED care volunteers may flag users, assess needs, or write
  notes; a volunteer may only act on assignments they hold.
- GET /api/care/assignments/{user_id} must not reveal another person's
  care status to non-volunteers (the person themselves and registered
  volunteers may see it).
- Nobody can make themselves a volunteer: only a steward appoints one.
"""
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.care_outreach import router as care_router
from app.auth.middleware import require_auth, require_steward
from fastapi import Depends, HTTPException

from .helpers import seed_app_db

REASON = "pattern_fake_offers"


def _seed_volunteer(db_path: str, user_id: str, name: str = "Vol"):
    conn = sqlite3.connect(db_path)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO care_volunteers
           (user_id, name, training, currently_supporting, max_capacity,
            supervision_partner_id, joined_at, last_supervision)
           VALUES (?, ?, ?, 0, 3, NULL, ?, ?)""",
        (user_id, name, '["active_listening"]', now, now),
    )
    conn.commit()
    conn.close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    db_path = tmp_path / "data" / "gap187.db"
    tokens = seed_app_db(
        str(db_path),
        cell_id="cell-1",
        members=("vol-1", "vol-2", "user-a"),
        extra_users=("user-b", "user-c"),
    )
    _seed_volunteer(str(db_path), "vol-1", "Vera")
    _seed_volunteer(str(db_path), "vol-2", "Sam")
    monkeypatch.setenv("DB_PATH", str(db_path))
    app = FastAPI()
    app.include_router(care_router)

    async def steward_is_vol_1(user=Depends(require_auth)):
        # Trust scoring is tested elsewhere; here vol-1 holds steward trust.
        if user.id != "vol-1":
            raise HTTPException(status_code=403, detail="steward only")
        return user
    app.dependency_overrides[require_steward] = steward_is_vol_1
    return TestClient(app, raise_server_exceptions=False), tokens, str(db_path)


def _flag(c, tokens, volunteer, target):
    return c.post(
        "/api/care/flag",
        json={"user_id": target, "reason": REASON},
        headers={"Authorization": f"Bearer {tokens[volunteer]}"},
    )


def test_anonymous_rejected_on_every_endpoint(client):
    c, _, _ = client
    requests = [
        ("POST", "/api/care/volunteers", None,
         {"user_id": "user-b", "name": "B", "training": [], "supervision_partner_id": "vol-1"}),
        ("GET", "/api/care/volunteers/available", None, None),
        ("POST", "/api/care/flag", None,
         {"user_id": "user-b", "reason": REASON}),
        ("GET", "/api/care/assignments/active", None, None),
        ("GET", "/api/care/assignments/user-b", None, None),
        ("POST", "/api/care/notes", None,
         {"assignment_id": "a1", "volunteer_id": "vol-1", "note": "n"}),
        ("POST", "/api/care/convert", None, {"assignment_id": "a1"}),
        ("POST", "/api/care/chose-to-leave", {"assignment_id": "a1"}, None),
        ("POST", "/api/care/assess", None,
         {"user_id": "user-b", "volunteer_id": "vol-1"}),
        ("GET", "/api/care/access/user-b", None, None),
        ("GET", "/api/care/metrics", None, None),
        ("GET", "/api/care/experiences", None, None),
        ("POST", "/api/care/infiltrator", {"user_id": "user-b"}, None),
    ]
    for method, path, params, json_body in requests:
        r = c.request(method, path, params=params, json=json_body)
        assert r.status_code == 401, (
            f"{method} {path} without auth -> {r.status_code}: {r.text}"
        )


def test_non_volunteer_cannot_flag(client):
    c, tokens, _ = client
    r = _flag(c, tokens, "user-a", "user-b")
    assert r.status_code == 403


def test_non_volunteer_cannot_assess(client):
    c, tokens, _ = client
    r = c.post(
        "/api/care/assess",
        json={"user_id": "user-b", "volunteer_id": "user-a"},
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403


def test_assignment_hidden_from_non_volunteers(client):
    c, tokens, _ = client
    r = _flag(c, tokens, "vol-1", "user-b")
    assert r.status_code == 200, r.text

    # user-a is not a care volunteer: no visibility into user-b's care status
    r = c.get(
        "/api/care/assignments/user-b",
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403
    assert "flagged_user_id" not in r.text

    # a registered volunteer may see it
    r = c.get(
        "/api/care/assignments/user-b",
        headers={"Authorization": f"Bearer {tokens['vol-1']}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["assignment"]["flagged_user_id"] == "user-b"

    # the person themselves may see their own
    r = c.get(
        "/api/care/assignments/user-b",
        headers={"Authorization": f"Bearer {tokens['user-b']}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["assignment"]["flagged_user_id"] == "user-b"


def test_non_volunteer_cannot_write_notes(client):
    c, tokens, _ = client
    r = _flag(c, tokens, "vol-1", "user-b")
    assert r.status_code == 200, r.text
    assignment_id = r.json()["assignment"]["id"]

    r = c.post(
        "/api/care/notes",
        json={"assignment_id": assignment_id, "volunteer_id": "user-a", "note": "snooping"},
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403


def test_volunteer_cannot_write_notes_on_others_assignments(client):
    c, tokens, _ = client
    r = _flag(c, tokens, "vol-1", "user-b")
    assert r.status_code == 200, r.text
    assignment = r.json()["assignment"]
    holder = assignment["volunteer_id"]
    other = "vol-2" if holder == "vol-1" else "vol-1"

    r = c.post(
        "/api/care/notes",
        json={"assignment_id": assignment["id"], "volunteer_id": other, "note": "not mine"},
        headers={"Authorization": f"Bearer {tokens[other]}"},
    )
    assert r.status_code == 403

    # the holder may write notes
    r = c.post(
        "/api/care/notes",
        json={"assignment_id": assignment["id"], "volunteer_id": holder, "note": "checked in"},
        headers={"Authorization": f"Bearer {tokens[holder]}"},
    )
    assert r.status_code == 200, r.text


def test_cannot_assess_someone_elses_active_case(client):
    c, tokens, _ = client
    r = _flag(c, tokens, "vol-1", "user-b")
    assert r.status_code == 200, r.text
    holder = r.json()["assignment"]["volunteer_id"]
    other = "vol-2" if holder == "vol-1" else "vol-1"

    r = c.post(
        "/api/care/assess",
        json={"user_id": "user-b", "volunteer_id": other},
        headers={"Authorization": f"Bearer {tokens[other]}"},
    )
    assert r.status_code == 403


def test_assessment_volunteer_must_be_caller(client):
    c, tokens, _ = client
    # vol-2 claims vol-1 as the assessing volunteer
    r = c.post(
        "/api/care/assess",
        json={"user_id": "user-c", "volunteer_id": "vol-1"},
        headers={"Authorization": f"Bearer {tokens['vol-2']}"},
    )
    assert r.status_code == 403


def test_nobody_can_make_themselves_a_volunteer(client):
    c, tokens, _ = client
    body = {
        "user_id": "user-a", "name": "A", "training": ["active_listening"],
        "supervision_partner_id": "vol-1",
    }
    r = c.post("/api/care/volunteers", json=body,
               headers={"Authorization": f"Bearer {tokens['user-a']}"})
    assert r.status_code == 403
    # and so user-a still cannot read the caseload
    r = c.get("/api/care/assignments/active",
              headers={"Authorization": f"Bearer {tokens['user-a']}"})
    assert r.status_code == 403


def test_steward_appoints_a_volunteer(client):
    c, tokens, _ = client
    body = {
        "user_id": "user-a", "name": "A", "training": ["active_listening"],
        "supervision_partner_id": "vol-1",
    }
    r = c.post("/api/care/volunteers", json=body,
               headers={"Authorization": f"Bearer {tokens['vol-1']}"})
    assert r.status_code == 200, r.text
    r = c.get("/api/care/assignments/active",
              headers={"Authorization": f"Bearer {tokens['user-a']}"})
    assert r.status_code == 200, r.text


def test_registered_volunteer_can_flag(client):
    c, tokens, _ = client
    r = _flag(c, tokens, "vol-1", "user-b")
    assert r.status_code == 200, r.text
    assert r.json()["assignment"]["flagged_user_id"] == "user-b"


def test_active_assignments_hidden_from_non_volunteers(client):
    c, tokens, _ = client
    r = _flag(c, tokens, "vol-1", "user-b")
    assert r.status_code == 200, r.text

    # A logged-in non-volunteer must not see the caseload
    r = c.get(
        "/api/care/assignments/active",
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403
    assert "flagged_user_id" not in r.text

    # A registered volunteer may
    r = c.get(
        "/api/care/assignments/active",
        headers={"Authorization": f"Bearer {tokens['vol-1']}"},
    )
    assert r.status_code == 200, r.text
    assert any(
        a["flagged_user_id"] == "user-b" for a in r.json()["assignments"]
    )


def test_convert_requires_assignment_holder(client):
    c, tokens, _ = client
    r = _flag(c, tokens, "vol-1", "user-b")
    assert r.status_code == 200, r.text
    assignment = r.json()["assignment"]
    holder = assignment["volunteer_id"]
    other = "vol-2" if holder == "vol-1" else "vol-1"

    # Non-volunteer cannot mark converted
    r = c.post(
        "/api/care/convert",
        json={"assignment_id": assignment["id"]},
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403

    # A volunteer who does not hold the assignment cannot either
    r = c.post(
        "/api/care/convert",
        json={"assignment_id": assignment["id"]},
        headers={"Authorization": f"Bearer {tokens[other]}"},
    )
    assert r.status_code == 403

    # The holding volunteer can
    r = c.post(
        "/api/care/convert",
        json={"assignment_id": assignment["id"]},
        headers={"Authorization": f"Bearer {tokens[holder]}"},
    )
    assert r.status_code == 200, r.text


def test_chose_to_leave_requires_assignment_holder(client):
    c, tokens, _ = client
    r = _flag(c, tokens, "vol-1", "user-b")
    assert r.status_code == 200, r.text
    assignment = r.json()["assignment"]
    holder = assignment["volunteer_id"]
    other = "vol-2" if holder == "vol-1" else "vol-1"

    r = c.post(
        "/api/care/chose-to-leave",
        params={"assignment_id": assignment["id"]},
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403

    r = c.post(
        "/api/care/chose-to-leave",
        params={"assignment_id": assignment["id"]},
        headers={"Authorization": f"Bearer {tokens[other]}"},
    )
    assert r.status_code == 403

    r = c.post(
        "/api/care/chose-to-leave",
        params={"assignment_id": assignment["id"]},
        headers={"Authorization": f"Bearer {tokens[holder]}"},
    )
    assert r.status_code == 200, r.text


def test_access_level_self_or_volunteer_only(client):
    c, tokens, _ = client

    # A non-volunteer may not look up another person's access level
    r = c.get(
        "/api/care/access/user-b",
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403

    # The person themselves may
    r = c.get(
        "/api/care/access/user-a",
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["user_id"] == "user-a"

    # A registered volunteer may
    r = c.get(
        "/api/care/access/user-b",
        headers={"Authorization": f"Bearer {tokens['vol-1']}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["user_id"] == "user-b"


def test_experience_suggestion_self_or_volunteer_only(client):
    c, tokens, _ = client

    # The static list is fine for any authenticated user
    r = c.get(
        "/api/care/experiences",
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 200, r.text

    # But a personal suggestion reveals something about the person's
    # case, so it is self-or-volunteer only
    r = c.get(
        "/api/care/experiences",
        params={"user_id": "user-b"},
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403

    r = c.get(
        "/api/care/experiences",
        params={"user_id": "user-a"},
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 200, r.text
    assert "suggested_experience" in r.json()

    r = c.get(
        "/api/care/experiences",
        params={"user_id": "user-b"},
        headers={"Authorization": f"Bearer {tokens['vol-1']}"},
    )
    assert r.status_code == 200, r.text


def test_infiltrator_handler_requires_volunteer(client):
    c, tokens, _ = client

    # Non-volunteer may not trigger network protection on someone
    r = c.post(
        "/api/care/infiltrator",
        params={"user_id": "user-b"},
        headers={"Authorization": f"Bearer {tokens['user-a']}"},
    )
    assert r.status_code == 403

    # A registered volunteer may
    r = c.post(
        "/api/care/infiltrator",
        params={"user_id": "user-b"},
        headers={"Authorization": f"Bearer {tokens['vol-1']}"},
    )
    assert r.status_code == 200, r.text
