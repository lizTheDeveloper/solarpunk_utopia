"""Community fridge: acceptance tests from
openspec/changes/feature-community-fridge/design.md (items 1-11).

Privacy is the point of this feature: taking food and dropping it off must
never create a record about a person, and the public view of a fridge must
carry no user ids or names.
"""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from tests.conftest import init_test_db, register_user

FRIDGE_TABLES = ("fridges", "fridge_keepers", "fridge_items", "fridge_wants", "fridge_checks")
T0 = datetime(2026, 10, 10, 9, 0, 0, tzinfo=timezone.utc)


class Clock:
    """A settable 'now' for the fridge service."""

    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def tick(self, **kw):
        self.now = self.now + timedelta(**kw)


@pytest.fixture
def clock(monkeypatch):
    from app.services import fridge_service
    c = Clock(T0)
    monkeypatch.setattr(fridge_service, "utcnow", c)
    fridge_service.reset_rate_limiter()
    yield c
    fridge_service.reset_rate_limiter()


@pytest.fixture
def client(tmp_path, monkeypatch, clock):
    db = str(tmp_path / "fridge.db")
    init_test_db(db)
    monkeypatch.setenv("DB_PATH", db)
    from app.main import app
    c = TestClient(app)
    c.csrf = c.post("/auth/csrf-token").json()["csrf_token"]
    c.db_path = db
    return c


def _person(c, name):
    """Headers for a signed-in person, plus their user id."""
    token = register_user(c, name)
    h = {"Authorization": f"Bearer {token}", "X-CSRF-Token": c.csrf}
    uid = c.get("/auth/me", headers=h).json()["id"]
    return h, uid


def _anon(c):
    return {"X-CSRF-Token": c.csrf}


def _make_fridge(c, h, **extra):
    body = {"name": "Laundromat fridge", "place": "outside the laundromat on 4th", "hours": "always open"}
    body.update(extra)
    r = c.post("/api/fridges", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _add(c, h, fid, *items):
    return c.post(f"/api/fridges/{fid}/items", json={"items": list(items)}, headers=h)


def _db(c):
    conn = sqlite3.connect(c.db_path)
    conn.row_factory = sqlite3.Row
    return conn


# 1 ---------------------------------------------------------------------------

def test_1_public_view_works_without_a_session_and_names_nobody(client):
    keeper, keeper_id = _person(client, "Zebediah Quillfeather")
    donor, donor_id = _person(client, "Ottoline Brackwater")
    fid = _make_fridge(client, keeper)
    assert _add(client, donor, fid, {"what": "apples", "amount": "6", "category": "produce"}).status_code == 201
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": 3}, headers=keeper).status_code == 201
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "clean"}, headers=keeper).status_code == 201
    assert client.post(f"/api/fridges/{fid}/wants", json={"what": "bread"}, headers=keeper).status_code == 201

    plain = TestClient(client.app)  # no cookies, no token
    listing = plain.get("/api/fridges")
    one = plain.get(f"/api/fridges/{fid}")
    assert listing.status_code == 200 and one.status_code == 200

    body = one.json()
    assert [i["what"] for i in body["items"]] == ["apples"]
    assert body["care"]["last_temp"]["value"] == 3
    assert body["care"]["last_clean"]
    assert [w["what"] for w in body["wants"]] == ["bread"]
    assert listing.json()[0]["in_count"] == 1

    for text in (listing.text, one.text):
        for secret in (keeper_id, donor_id, "Zebediah", "Quillfeather", "Ottoline", "Brackwater"):
            assert secret not in text


# 2 ---------------------------------------------------------------------------

def test_2_adding_needs_a_session_and_items_have_no_author(client):
    keeper, _ = _person(client, "keeper2")
    fid = _make_fridge(client, keeper)
    r = client.post(f"/api/fridges/{fid}/items", json={"items": [{"what": "rice", "category": "packaged"}]},
                    headers=_anon(client))
    assert r.status_code == 401
    assert _add(client, keeper, fid, {"what": "rice", "category": "packaged"}).status_code == 201

    with _db(client) as conn:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(fridge_items)")}
    assert cols, "fridge_items table exists"
    forbidden = {"user_id", "author", "author_id", "added_by", "created_by", "donor", "donor_id",
                 "taker", "taker_id", "taken_by", "by_user_id", "owner_id", "agent_id"}
    assert not cols & forbidden, cols & forbidden
    assert not any("user" in c or "author" in c or "by" == c.split("_")[-1] for c in cols), cols


# 3 ---------------------------------------------------------------------------

def test_3_gone_records_nothing_about_the_caller(client):
    keeper, _ = _person(client, "keeper3")
    taker, taker_id = _person(client, "taker3")
    fid = _make_fridge(client, keeper)
    r = _add(client, taker, fid, {"what": "soup", "category": "prepared"})
    item_id = r.json()["items"][0]["id"]

    r = client.post(f"/api/fridges/{fid}/items/{item_id}/gone", headers=taker)
    assert r.status_code == 200
    r = client.post(f"/api/fridges/{fid}/items/{item_id}/gone", headers=taker)
    assert r.status_code == 200, "idempotent"
    assert client.get(f"/api/fridges/{fid}").json()["items"] == []

    with _db(client) as conn:
        for table in FRIDGE_TABLES:
            for row in conn.execute(f"SELECT * FROM {table}"):
                assert taker_id not in [str(v) for v in tuple(row)], f"{table} holds the caller's id"


# 4 ---------------------------------------------------------------------------

def test_4_good_until_is_clamped_and_never_in_the_past(client):
    h, _ = _person(client, "donor4")
    fid = _make_fridge(client, h)
    ten_days = (T0 + timedelta(days=10)).date().isoformat()
    r = _add(client, h, fid, {"what": "lasagne", "category": "prepared", "good_until": ten_days})
    assert r.status_code == 201, r.text
    assert r.json()["items"][0]["good_until"] == (T0 + timedelta(days=3)).date().isoformat()

    default = _add(client, h, fid, {"what": "curry", "category": "prepared"}).json()["items"][0]
    assert default["good_until"] == (T0 + timedelta(days=2)).date().isoformat()

    yesterday = (T0 - timedelta(days=1)).date().isoformat()
    r = _add(client, h, fid, {"what": "milk", "category": "dairy", "good_until": yesterday})
    assert r.status_code == 422


# 5 ---------------------------------------------------------------------------

def test_5_expired_items_move_to_check_and_clear(client, clock):
    h, _ = _person(client, "donor5")
    fid = _make_fridge(client, h)
    old = _add(client, h, fid, {"what": "salad", "category": "prepared"}).json()["items"][0]
    clock.tick(days=3)  # prepared defaults to 2 days
    fresh = _add(client, h, fid, {"what": "tins", "category": "packaged"}).json()["items"][0]

    body = client.get(f"/api/fridges/{fid}").json()
    assert [i["id"] for i in body["items"]] == [fresh["id"]]
    assert body["needs_clearing_count"] == 1

    r = client.get(f"/api/fridges/{fid}/clearing", headers=h)
    assert r.status_code == 200
    assert [i["id"] for i in r.json()] == [old["id"]]

    assert client.post(f"/api/fridges/{fid}/items/{old['id']}/clear", headers=h).status_code == 200
    assert client.get(f"/api/fridges/{fid}").json()["needs_clearing_count"] == 0


# 6 ---------------------------------------------------------------------------

def test_6_warm_fridge_warns_until_a_cold_reading(client, clock):
    h, _ = _person(client, "keeper6")
    fid = _make_fridge(client, h)
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": 8}, headers=h).status_code == 201
    assert client.get(f"/api/fridges/{fid}").json()["temp_warning"] is True
    assert client.get("/api/fridges").json()[0]["temp_warning"] is True

    clock.tick(minutes=30)
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "clean"}, headers=h).status_code == 201
    assert client.get(f"/api/fridges/{fid}").json()["temp_warning"] is True, "only a temp check clears it"

    clock.tick(minutes=30)
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": 4}, headers=h).status_code == 201
    assert client.get(f"/api/fridges/{fid}").json()["temp_warning"] is False

    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp"}, headers=h).status_code == 422
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": 45}, headers=h).status_code == 422


# 7 ---------------------------------------------------------------------------

def test_7_stale_after_a_day_without_activity(client, clock):
    h, _ = _person(client, "keeper7")
    fid = _make_fridge(client, h)
    _add(client, h, fid, {"what": "bread", "category": "bread"})
    assert client.get(f"/api/fridges/{fid}").json()["stale"] is False

    clock.tick(hours=23)
    assert client.get(f"/api/fridges/{fid}").json()["stale"] is False
    clock.tick(hours=2)
    assert client.get(f"/api/fridges/{fid}").json()["stale"] is True
    assert client.get("/api/fridges").json()[0]["stale"] is True

    client.post(f"/api/fridges/{fid}/checks", json={"kind": "clean"}, headers=h)
    assert client.get(f"/api/fridges/{fid}").json()["stale"] is False


# 8 ---------------------------------------------------------------------------

def test_8_only_keepers_edit_and_paused_fridges_take_nothing(client):
    keeper, _ = _person(client, "keeper8")
    other, other_id = _person(client, "other8")
    fid = _make_fridge(client, keeper)

    assert client.patch(f"/api/fridges/{fid}", json={"hours": "8-8"}, headers=other).status_code == 403
    assert client.post(f"/api/fridges/{fid}/wants", json={"what": "milk"}, headers=other).status_code == 403

    r = client.patch(f"/api/fridges/{fid}", json={"status": "paused", "hours": "8-8"}, headers=keeper)
    assert r.status_code == 200, r.text
    assert client.get(f"/api/fridges/{fid}").json()["status"] == "paused"
    assert _add(client, other, fid, {"what": "eggs", "category": "dairy"}).status_code == 409

    assert client.post(f"/api/fridges/{fid}/keepers", json={"user_id": other_id}, headers=keeper).status_code == 200
    assert client.patch(f"/api/fridges/{fid}", json={"status": "open"}, headers=other).status_code == 200


# 9 ---------------------------------------------------------------------------

def test_9_rate_limit_after_sixty_items_an_hour(client, clock):
    h, _ = _person(client, "busy9")
    fid = _make_fridge(client, h)
    batch = [{"what": f"tin {i}", "category": "packaged"} for i in range(20)]
    for _ in range(3):
        assert _add(client, h, fid, *batch).status_code == 201
    assert _add(client, h, fid, {"what": "one more", "category": "packaged"}).status_code == 429

    clock.tick(minutes=61)
    assert _add(client, h, fid, {"what": "one more", "category": "packaged"}).status_code == 201


# 10 --------------------------------------------------------------------------

def test_10_anonymous_care_check_is_unnamed(client):
    h, uid = _person(client, "Marigold Tenney")
    fid = _make_fridge(client, h)
    r = client.post(f"/api/fridges/{fid}/checks", json={"kind": "clean", "anonymous": True}, headers=h)
    assert r.status_code == 201
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "problem", "note": "door sticks"},
                       headers=h).status_code == 201

    with _db(client) as conn:
        rows = conn.execute("SELECT kind, by_user_id FROM fridge_checks ORDER BY at, rowid").fetchall()
    assert [(r["kind"], r["by_user_id"]) for r in rows] == [("clean", None), ("problem", uid)]

    assert client.get(f"/api/fridges/{fid}/checks", headers=_anon(client)).status_code == 401
    checks = client.get(f"/api/fridges/{fid}/checks", headers=h).json()
    by_kind = {c["kind"]: c["by"] for c in checks}
    assert by_kind == {"clean": "someone", "problem": "Marigold"}
    assert uid not in json.dumps(checks)


# 11 --------------------------------------------------------------------------

def test_11_only_the_two_reads_are_public():
    from tests.security.test_auth_wall import PUBLIC
    fridge_public = {(m, p) for m, p in PUBLIC if p.startswith("/api/fridges")}
    assert fridge_public == {("GET", "/api/fridges"), ("GET", "/api/fridges/{fridge_id}")}


# Sharing spots: pantries and pop-up tables ------------------------------------

def test_12_a_popup_that_has_ended_is_hidden_and_takes_nothing(client, clock):
    h, _ = _person(client, "student12")
    ends = (T0 + timedelta(hours=3)).isoformat()
    r = client.post("/api/fridges", json={"name": "Clothes swap", "kind": "table", "place": "quad",
                                          "starts_at": T0.isoformat(), "ends_at": ends}, headers=h)
    assert r.status_code == 201, r.text
    spot = r.json()
    assert spot["kind"] == "table" and spot["status"] == "open"
    assert spot["rules"] == {"accepts": [], "refuses": []}, "tables start with no rules"
    fid = spot["id"]
    assert _add(client, h, fid, {"what": "jumper", "category": "goods"}).status_code == 201

    clock.tick(hours=4)
    assert client.get(f"/api/fridges/{fid}").json()["status"] == "ended"
    assert [f["id"] for f in client.get("/api/fridges").json()] == []
    assert [f["id"] for f in client.get("/api/fridges?include_ended=1").json()] == [fid]
    assert _add(client, h, fid, {"what": "scarf", "category": "goods"}).status_code == 409


def test_13_popup_times_must_make_sense(client):
    h, _ = _person(client, "student13")
    base = {"name": "Potluck", "kind": "table", "place": "room 4"}
    past = (T0 - timedelta(hours=1)).isoformat()
    later = (T0 + timedelta(hours=2)).isoformat()
    sooner = (T0 + timedelta(hours=1)).isoformat()
    assert client.post("/api/fridges", json={**base, "ends_at": past}, headers=h).status_code == 422
    assert client.post("/api/fridges", json={**base, "starts_at": later, "ends_at": sooner},
                       headers=h).status_code == 422
    assert client.post("/api/fridges", json={**base, "kind": "boat"}, headers=h).status_code == 422
    r = client.post("/api/fridges", json={"name": "Quick", "kind": "pantry", "place": "hall"}, headers=h)
    assert r.status_code == 201, "name, kind and place are enough"
    assert r.json()["rules"]["accepts"], "pantries get the default rules"


def test_14_goods_never_expire(client, clock):
    h, _ = _person(client, "student14")
    fid = _make_fridge(client, h, kind="pantry")
    item = _add(client, h, fid, {"what": "textbooks", "category": "goods",
                                 "good_until": (T0 + timedelta(days=1)).date().isoformat()}).json()["items"][0]
    assert item["good_until"] is None
    clock.tick(days=400)
    body = client.get(f"/api/fridges/{fid}").json()
    assert [i["id"] for i in body["items"]] == [item["id"]]
    assert body["needs_clearing_count"] == 0
    assert client.get(f"/api/fridges/{fid}/clearing", headers=h).json() == []


def test_15_temperature_is_only_for_fridges(client):
    h, _ = _person(client, "student15")
    table = _make_fridge(client, h, kind="table")
    r = client.post(f"/api/fridges/{table}/checks", json={"kind": "temp", "temp_c": 9}, headers=h)
    assert r.status_code == 422
    assert client.post(f"/api/fridges/{table}/checks", json={"kind": "clean"}, headers=h).status_code == 201
    assert client.get(f"/api/fridges/{table}").json()["temp_warning"] is False
    fridge = _make_fridge(client, h)
    assert client.get(f"/api/fridges/{fridge}").json()["kind"] == "fridge", "kind defaults to fridge"


# Safety-control audit ---------------------------------------------------------

def test_16_safety_controls_hold(client, clock):
    h, _ = _person(client, "auditor16")
    # A pop-up time without a zone is read as UTC, never a server error.
    naive_past = (T0 - timedelta(hours=1)).replace(tzinfo=None).isoformat()
    naive_future = (T0 + timedelta(hours=1)).replace(tzinfo=None).isoformat()
    base = {"name": "Swap", "kind": "table", "place": "quad"}
    assert client.post("/api/fridges", json={**base, "ends_at": naive_past}, headers=h).status_code == 422
    assert client.post("/api/fridges", json={**base, "ends_at": naive_future}, headers=h).status_code == 201

    # A warm fridge stays warm: not by a clean, not by a nonsense reading, not by renaming its kind.
    fid = _make_fridge(client, h)
    client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": 9}, headers=h)
    nan = client.post(f"/api/fridges/{fid}/checks", content='{"kind": "temp", "temp_c": NaN}',
                      headers={**h, "Content-Type": "application/json"})
    assert nan.status_code == 422
    assert client.patch(f"/api/fridges/{fid}", json={"kind": "pantry"}, headers=h).status_code == 422
    body = client.get(f"/api/fridges/{fid}").json()
    assert body["kind"] == "fridge" and body["temp_warning"] is True

    # One bad date in a batch rejects the whole batch and stores nothing.
    yesterday = (T0 - timedelta(days=1)).date().isoformat()
    r = _add(client, h, fid, {"what": "ok", "category": "bread"},
             {"what": "old", "category": "dairy", "good_until": yesterday})
    assert r.status_code == 422
    assert client.get(f"/api/fridges/{fid}").json()["items"] == []

    # Every item in a batch counts toward the hourly limit, and a refused batch costs nothing.
    batch = [{"what": f"tin {i}", "category": "packaged"} for i in range(20)]
    for _ in range(2):
        assert _add(client, h, fid, *batch).status_code == 201
    assert _add(client, h, fid, *batch[:19]).status_code == 201
    assert _add(client, h, fid, *batch[:2]).status_code == 429
    assert _add(client, h, fid, batch[0]).status_code == 201

    # Keeper-only writes stay keeper-only.
    other, other_id = _person(client, "other16")
    assert client.post(f"/api/fridges/{fid}/keepers", json={"user_id": other_id}, headers=other).status_code == 403
    want = client.post(f"/api/fridges/{fid}/wants", json={"what": "rice"}, headers=h).json()
    assert client.post(f"/api/fridges/{fid}/wants/{want['id']}/done", headers=other).status_code == 403


def test_17_keeper_can_end_a_popup_early_but_not_before_it_starts(client, clock):
    h, _ = _person(client, "student17")
    starts = T0 + timedelta(hours=1)
    r = client.post("/api/fridges", json={"name": "Swap", "kind": "table", "place": "quad",
                                          "starts_at": starts.isoformat(),
                                          "ends_at": (T0 + timedelta(hours=4)).isoformat()}, headers=h)
    fid = r.json()["id"]
    # Accepting things before starts_at is fine: people set a table up early.
    assert _add(client, h, fid, {"what": "mugs", "category": "goods"}).status_code == 201

    clock.tick(hours=2)
    # ends_at must still come after starts_at.
    r = client.patch(f"/api/fridges/{fid}", json={"ends_at": T0.isoformat()}, headers=h)
    assert r.status_code == 422
    # Ending it early (ends_at already past, but after starts_at) is allowed.
    r = client.patch(f"/api/fridges/{fid}", json={"ends_at": (T0 + timedelta(hours=1, minutes=30)).isoformat()},
                     headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ended"
    assert _add(client, h, fid, {"what": "more mugs", "category": "goods"}).status_code == 409
