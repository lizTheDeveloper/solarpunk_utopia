"""Breaker tests for the community fridge. They attack privacy, authorization,
input handling, time logic and the rate limiter. Tests that fail are real
defects (or required policy not yet built); each failing test says why.
"""
import json
import sqlite3
import threading
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from tests.test_fridge import (  # noqa: F401  (fixtures + helpers reused)
    T0, FRIDGE_TABLES, _add, _anon, _db, _make_fridge, _person, client, clock,
)

JSON = {"Content-Type": "application/json"}


def _item(what="soup", category="prepared", **kw):
    return {"what": what, "category": category, **kw}


def _all_rows(path):
    conn = sqlite3.connect(path)
    out = {}
    for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        out[t] = sorted(map(repr, conn.execute(f'SELECT * FROM "{t}"').fetchall()))
    conn.close()
    return out


def _no_500(client):
    c = TestClient(client.app, raise_server_exceptions=False)
    c.cookies.update(client.cookies)
    return c


# =============================== PRIVACY ======================================

def test_privacy_gone_and_add_write_nothing_linking_a_person_anywhere_in_db(client, clock):
    keeper, _ = _person(client, "pk")
    taker, taker_id = _person(client, "ptaker")
    fid = _make_fridge(client, keeper)
    iid = _add(client, keeper, fid, _item()).json()["items"][0]["id"]
    before = _all_rows(client.db_path)
    clock.tick(minutes=5)
    assert client.post(f"/api/fridges/{fid}/items/{iid}/gone", headers=taker).status_code == 200
    r = _add(client, taker, fid, _item("bread", "bread"))
    assert r.status_code == 201
    after = _all_rows(client.db_path)
    for table, rows in after.items():
        new = set(rows) - set(before.get(table, []))
        for row in new:
            assert taker_id not in row, f"{table} gained a row naming the taker: {row}"
    assert taker_id not in json.dumps(r.json())


def test_privacy_no_triggers_or_extra_user_columns_in_fridge_tables(client):
    h, uid = _person(client, "pt")
    fid = _make_fridge(client, h)
    with _db(client) as conn:
        triggers = conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()
        assert not [t for t in triggers if "fridge" in t[0]]
        for t in ("fridges", "fridge_items", "fridge_wants"):
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({t})")}
            assert not any(c in cols for c in ("updated_at", "updated_by", "user_id", "by_user_id")), (t, cols)


def test_privacy_error_responses_never_contain_ids_or_names(client):
    keeper, kid = _person(client, "Hildegard Pemberton")
    other, oid = _person(client, "Wilfred Oddsock")
    fid = _make_fridge(client, keeper)
    iid = _add(client, keeper, fid, _item()).json()["items"][0]["id"]
    resps = [
        client.patch(f"/api/fridges/{fid}", json={"name": "x"}, headers=other),
        client.post(f"/api/fridges/{fid}/keepers", json={"user_id": oid}, headers=other),
        client.post(f"/api/fridges/{fid}/items/nope/gone", headers=other),
        client.post(f"/api/fridges/{fid}/wants", json={"what": "x"}, headers=other),
    ]
    for r in resps:
        for secret in (kid, oid, "Hildegard", "Pemberton", "Wilfred", "Oddsock"):
            assert secret not in r.text


def test_privacy_keeper_route_and_checks_unauthenticated_are_401(client):
    h, _ = _person(client, "pk2")
    fid = _make_fridge(client, h)
    plain = _anon(client)
    for path in ("keeper", "checks", "clearing"):
        assert client.get(f"/api/fridges/{fid}/{path}", headers=plain).status_code == 401, path
    assert client.get(f"/api/fridges/{fid}/keeper").status_code == 401


def test_privacy_anonymous_check_hides_name_for_other_members_and_in_db(client, clock):
    a, aid = _person(client, "Anonymous Anna")
    b, _ = _person(client, "Reader Bob")
    fid = _make_fridge(client, a)
    client.post(f"/api/fridges/{fid}/checks", json={"kind": "clean", "anonymous": True}, headers=a)
    client.post(f"/api/fridges/{fid}/checks", json={"kind": "problem", "note": "x", "anonymous": True}, headers=a)
    r = client.get(f"/api/fridges/{fid}/checks", headers=b)
    assert aid not in r.text and "Anna" not in r.text
    assert {c["by"] for c in r.json()} == {"someone"}
    with _db(client) as conn:
        assert conn.execute("SELECT COUNT(*) FROM fridge_checks WHERE by_user_id IS NOT NULL").fetchone()[0] == 0




def test_privacy_extra_author_fields_in_item_body_are_not_stored_or_echoed(client):
    h, uid = _person(client, "pe")
    fid = _make_fridge(client, h)
    r = _add(client, h, fid, _item(author=uid, user_id=uid, donor="me"))
    assert uid not in r.text and "donor" not in r.text
    with _db(client) as conn:
        assert uid not in json.dumps([tuple(x) for x in conn.execute("SELECT * FROM fridge_items")])


def test_privacy_rate_limiter_key_not_persisted_anywhere(client):
    h, uid = _person(client, "prl")
    fid = _make_fridge(client, h)
    _add(client, h, fid, _item())
    conn = sqlite3.connect(client.db_path)
    for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        if t.startswith("fridge_items"):
            for row in conn.execute(f"SELECT * FROM {t}"):
                assert uid not in repr(row)


def test_privacy_public_view_has_no_keeper_fields_even_with_many_actors(client):
    k, kid = _person(client, "Kay Keeper")
    k2, k2id = _person(client, "Lou Second")
    fid = _make_fridge(client, k)
    client.post(f"/api/fridges/{fid}/keepers", json={"user_id": k2id}, headers=k)
    client.post(f"/api/fridges/{fid}/checks", json={"kind": "clean"}, headers=k2)
    client.post(f"/api/fridges/{fid}/wants", json={"what": "rice"}, headers=k2)
    text = TestClient(client.app).get(f"/api/fridges/{fid}").text + TestClient(client.app).get("/api/fridges").text
    for s in (kid, k2id, "Kay", "Lou", "by_user"):
        assert s.lower() not in text.lower(), s


# ============================ AUTHORIZATION ===================================

def test_authz_non_keeper_blocked_from_every_keeper_route(client):
    k, _ = _person(client, "ak")
    x, xid = _person(client, "ax")
    fid = _make_fridge(client, k)
    wid = client.post(f"/api/fridges/{fid}/wants", json={"what": "r"}, headers=k).json()["id"]
    assert client.patch(f"/api/fridges/{fid}", json={"status": "closed"}, headers=x).status_code == 403
    assert client.post(f"/api/fridges/{fid}/wants", json={"what": "r"}, headers=x).status_code == 403
    assert client.post(f"/api/fridges/{fid}/wants/{wid}/done", headers=x).status_code == 403
    assert client.post(f"/api/fridges/{fid}/keepers", json={"user_id": xid}, headers=x).status_code == 403
    assert client.get(f"/api/fridges/{fid}/keeper", headers=x).json() == {"is_keeper": False}
    assert client.get(f"/api/fridges/{fid}").json()["status"] == "open"


def test_authz_keeper_of_a_cannot_act_on_b(client):
    ka, _ = _person(client, "ka")
    kb, kbid = _person(client, "kb")
    a = _make_fridge(client, ka)
    b = _make_fridge(client, kb)
    wb = client.post(f"/api/fridges/{b}/wants", json={"what": "r"}, headers=kb).json()["id"]
    assert client.patch(f"/api/fridges/{b}", json={"name": "hax"}, headers=ka).status_code == 403
    assert client.post(f"/api/fridges/{b}/keepers", json={"user_id": _person(client, "ka")[1]}, headers=ka).status_code == 403
    assert client.post(f"/api/fridges/{b}/wants", json={"what": "r"}, headers=ka).status_code == 403
    assert client.post(f"/api/fridges/{b}/wants/{wb}/done", headers=ka).status_code == 403
    # mismatched want id: B's want via A's fridge id is a 404, never a completion
    assert client.post(f"/api/fridges/{a}/wants/{wb}/done", headers=ka).status_code == 404
    assert [w["what"] for w in client.get(f"/api/fridges/{b}").json()["wants"]] == ["r"]


def test_authz_item_of_fridge_b_via_fridge_a_id_is_404_and_untouched(client):
    ka, _ = _person(client, "ma")
    kb, _ = _person(client, "mb")
    a = _make_fridge(client, ka)
    b = _make_fridge(client, kb)
    ib = _add(client, kb, b, _item()).json()["items"][0]["id"]
    for verb in ("gone", "clear"):
        assert client.post(f"/api/fridges/{a}/items/{ib}/{verb}", headers=ka).status_code == 404
    assert len(client.get(f"/api/fridges/{b}").json()["items"]) == 1


def test_authz_nonexistent_fridge_is_404_everywhere_not_500(client):
    h, uid = _person(client, "nf")
    c = _no_500(client)
    hh = h
    ghost = "00000000-0000-0000-0000-000000000000"
    calls = [
        ("get", f"/api/fridges/{ghost}", None),
        ("get", f"/api/fridges/{ghost}/clearing", None),
        ("get", f"/api/fridges/{ghost}/checks", None),
        ("get", f"/api/fridges/{ghost}/keeper", None),
        ("post", f"/api/fridges/{ghost}/items", {"items": [_item()]}),
        ("post", f"/api/fridges/{ghost}/items/x/gone", None),
        ("post", f"/api/fridges/{ghost}/items/x/clear", None),
        ("post", f"/api/fridges/{ghost}/checks", {"kind": "clean"}),
        ("patch", f"/api/fridges/{ghost}", {"name": "x"}),
        ("post", f"/api/fridges/{ghost}/wants", {"what": "x"}),
        ("post", f"/api/fridges/{ghost}/wants/x/done", None),
        ("post", f"/api/fridges/{ghost}/keepers", {"user_id": uid}),
    ]
    for m, p, body in calls:
        kw = {"headers": hh}
        if body is not None:
            kw["json"] = body
        assert getattr(c, m)(p, **kw).status_code == 404, (m, p)


def test_authz_cannot_add_nonexistent_user_as_keeper(client):
    h, _ = _person(client, "kk")
    fid = _make_fridge(client, h)
    assert client.post(f"/api/fridges/{fid}/keepers", json={"user_id": "nobody"}, headers=h).status_code == 404


def test_authz_new_keeper_gains_and_only_gains_that_fridge(client):
    k, _ = _person(client, "g1")
    n, nid = _person(client, "g2")
    a = _make_fridge(client, k)
    b = _make_fridge(client, k)
    assert client.post(f"/api/fridges/{a}/keepers", json={"user_id": nid}, headers=k).status_code == 200
    assert client.patch(f"/api/fridges/{a}", json={"name": "ok"}, headers=n).status_code == 200
    assert client.patch(f"/api/fridges/{b}", json={"name": "no"}, headers=n).status_code == 403


def test_authz_unauthenticated_cannot_reach_any_write(client):
    h, _ = _person(client, "ua")
    fid = _make_fridge(client, h)
    anon = _anon(client)
    for m, p, b in [("post", "/api/fridges", {"name": "n", "place": "p"}),
                    ("patch", f"/api/fridges/{fid}", {"name": "z"}),
                    ("post", f"/api/fridges/{fid}/wants", {"what": "z"}),
                    ("post", f"/api/fridges/{fid}/checks", {"kind": "clean"}),
                    ("post", f"/api/fridges/{fid}/items/x/gone", None),
                    ("post", f"/api/fridges/{fid}/items/x/clear", None)]:
        kw = {"headers": anon}
        if b is not None:
            kw["json"] = b
        assert getattr(client, m)(p, **kw).status_code == 401, (m, p)


def test_authz_patch_refuses_kind_id_and_other_unknown_fields(client):
    h, _ = _person(client, "pf")
    fid = _make_fridge(client, h)
    for body in ({"kind": "pantry"}, {"id": "x"}, {"created_at": "x"}, {"in_count": 9}):
        assert client.patch(f"/api/fridges/{fid}", json=body, headers=h).status_code == 422


# ===================== POLICY DECISIONS BY THE LEAD ===========================

def test_policy_goods_refused_on_fridge_allowed_on_pantry_and_table(client):
    """Required policy (a): `goods` on kind=fridge must be 422 (cold storage is food only);
    pantry and table accept goods."""
    h, _ = _person(client, "pg")
    fridge = _make_fridge(client, h)
    pantry = _make_fridge(client, h, kind="pantry")
    table = _make_fridge(client, h, kind="table")
    assert _add(client, h, fridge, _item("shirt", "goods")).status_code == 422
    assert _add(client, h, pantry, _item("shirt", "goods")).status_code == 201
    assert _add(client, h, table, _item("shirt", "goods")).status_code == 201


def test_policy_goods_in_mixed_batch_on_fridge_stores_nothing_and_costs_no_budget(client):
    """Required policy (a): a mixed batch containing goods on a fridge is rejected whole
    (422), stores nothing, and does not spend rate-limit budget."""
    h, _ = _person(client, "pgm")
    fid = _make_fridge(client, h)
    r = _add(client, h, fid, _item("ok", "bread"), _item("shirt", "goods"))
    assert r.status_code == 422
    assert client.get(f"/api/fridges/{fid}").json()["items"] == []
    for _ in range(3):
        assert _add(client, h, fid, *[_item(f"t{i}", "packaged") for i in range(20)]).status_code == 201


def test_policy_clear_unexpired_item_is_keeper_only(client):
    """Required policy (b): clearing an item that is NOT past good_until is keeper-only (403)."""
    k, _ = _person(client, "ck")
    x, _ = _person(client, "cx")
    fid = _make_fridge(client, k)
    iid = _add(client, k, fid, _item()).json()["items"][0]["id"]
    assert client.post(f"/api/fridges/{fid}/items/{iid}/clear", headers=x).status_code == 403
    assert len(client.get(f"/api/fridges/{fid}").json()["items"]) == 1
    assert client.post(f"/api/fridges/{fid}/items/{iid}/clear", headers=k).status_code == 200
    assert client.get(f"/api/fridges/{fid}").json()["items"] == []


def test_policy_goods_clear_is_keeper_only_since_they_never_expire(client):
    """Required policy (b): goods never pass good_until, so non-keepers can never clear them."""
    k, _ = _person(client, "cgk")
    x, _ = _person(client, "cgx")
    fid = _make_fridge(client, k, kind="pantry")
    iid = _add(client, k, fid, _item("book", "goods")).json()["items"][0]["id"]
    assert client.post(f"/api/fridges/{fid}/items/{iid}/clear", headers=x).status_code == 403


def test_policy_anyone_may_clear_expired_item(client, clock):
    k, _ = _person(client, "ce1")
    x, _ = _person(client, "ce2")
    fid = _make_fridge(client, k)
    iid = _add(client, k, fid, _item()).json()["items"][0]["id"]
    clock.tick(days=3)
    assert client.post(f"/api/fridges/{fid}/items/{iid}/clear", headers=x).status_code == 200
    assert client.get(f"/api/fridges/{fid}/clearing", headers=x).json() == []


def test_policy_clear_boundary_on_good_until_day_is_not_yet_expired(client, clock):
    """Required policy (b) + design: an item is past good_until only after the good_until day
    ends; on that day a non-keeper may not clear it."""
    k, _ = _person(client, "cb1")
    x, _ = _person(client, "cb2")
    fid = _make_fridge(client, k)
    iid = _add(client, k, fid, _item(good_until=(T0 + timedelta(days=1)).date().isoformat())).json()["items"][0]["id"]
    clock.tick(days=1, hours=14)  # 23:00 on the good_until day
    assert client.post(f"/api/fridges/{fid}/items/{iid}/clear", headers=x).status_code == 403
    clock.tick(hours=1)  # midnight, now past
    assert client.post(f"/api/fridges/{fid}/items/{iid}/clear", headers=x).status_code == 200


def test_gone_is_open_to_any_signed_in_person_even_unexpired(client):
    k, _ = _person(client, "go1")
    x, _ = _person(client, "go2")
    fid = _make_fridge(client, k)
    iid = _add(client, k, fid, _item()).json()["items"][0]["id"]
    assert client.post(f"/api/fridges/{fid}/items/{iid}/gone", headers=x).status_code == 200


# ================================ INPUT =======================================

@pytest.mark.parametrize("n,ok", [(0, False), (1, True), (20, True), (21, False), (500, False)])
def test_input_batch_sizes(client, n, ok):
    h, _ = _person(client, f"b{n}")
    fid = _make_fridge(client, h)
    r = _add(client, h, fid, *[_item(f"i{i}", "packaged") for i in range(n)])
    assert (r.status_code == 201) == ok, r.text
    if not ok:
        assert r.status_code == 422


def test_input_missing_or_malformed_bodies_are_422_not_500(client):
    h, _ = _person(client, "mb1")
    fid = _make_fridge(client, h)
    c = _no_500(client)
    for body in ('{"items": null}', '{"items": [null]}', '[]', '"x"', '{', '', '{"items":{}}',
                 '{"items":[{"what":"a","category":null}]}', '{"items":[{"what":null,"category":"bread"}]}'):
        r = c.post(f"/api/fridges/{fid}/items", content=body, headers={**h, **JSON})
        assert r.status_code == 422, (body, r.status_code)


def test_input_string_length_boundaries(client):
    h, _ = _person(client, "len")
    fid = _make_fridge(client, h)
    assert _add(client, h, fid, _item("a" * 80, amount="b" * 40)).status_code == 201
    assert _add(client, h, fid, _item("a" * 81)).status_code == 422
    assert _add(client, h, fid, _item("a", amount="b" * 41)).status_code == 422
    assert _add(client, h, fid, _item("")).status_code == 422
    big = _no_500(client).post(f"/api/fridges/{fid}/items", json={"items": [_item("x" * 5_000_000)]}, headers=h)
    assert big.status_code == 422


def test_input_unicode_and_sqlish_strings_round_trip_verbatim(client):
    h, _ = _person(client, "uni")
    fid = _make_fridge(client, h)
    whats = ["'; DROP TABLE fridge_items;--", "café \U0001F34E ‮ rtl", "中文菜", "<script>alert(1)</script>", '" OR 1=1 --']
    r = _add(client, h, fid, *[_item(w, "other") for w in whats])
    assert r.status_code == 201
    got = {i["what"] for i in client.get(f"/api/fridges/{fid}").json()["items"]}
    assert got == {w.strip() for w in whats}


def test_input_emoji_80_chars_counts_characters_not_bytes(client):
    h, _ = _person(client, "emo")
    fid = _make_fridge(client, h)
    assert _add(client, h, fid, _item("\U0001F34E" * 80)).status_code == 201


def test_input_whitespace_only_what_is_refused(client):
    """An item whose `what` is only spaces passes Field(min_length=1) and is then stripped
    to an empty string and stored: a blank row in the public 'what's in now' list. what is
    'required' per design.md."""
    h, _ = _person(client, "ws")
    fid = _make_fridge(client, h)
    r = _add(client, h, fid, _item("    ", "bread"))
    assert r.status_code == 422, r.text


def test_input_whitespace_only_fridge_name_or_place_is_refused(client):
    """Creating a spot named '   ' stores an empty name (stripped after validation). name and
    place are required (design.md: name, kind and place)."""
    h, _ = _person(client, "wsn")
    r = client.post("/api/fridges", json={"name": "   ", "place": "somewhere"}, headers=h)
    assert r.status_code == 422, r.text
    r = client.post("/api/fridges", json={"name": "ok", "place": "   "}, headers=h)
    assert r.status_code == 422, r.text


def test_input_whitespace_only_name_on_patch_is_refused(client):
    """PATCH name='   ' strips to '' and is stored, erasing the spot's name."""
    h, _ = _person(client, "wsp")
    fid = _make_fridge(client, h)
    r = client.patch(f"/api/fridges/{fid}", json={"name": "    "}, headers=h)
    assert r.status_code == 422, r.text
    assert client.get(f"/api/fridges/{fid}").json()["name"].strip() != ""


def test_input_whitespace_only_want_is_refused(client):
    """A want of '   ' is stored as an empty chip on the public page."""
    h, _ = _person(client, "wsw")
    fid = _make_fridge(client, h)
    r = client.post(f"/api/fridges/{fid}/wants", json={"what": "   "}, headers=h)
    assert r.status_code == 422, r.text


def test_input_lone_surrogate_is_422_not_500(client):
    """JSON \\ud800 decodes to a lone surrogate which sqlite cannot encode: the request
    crashes with a server error instead of a validation error."""
    h, _ = _person(client, "sur")
    fid = _make_fridge(client, h)
    c = _no_500(client)
    r = c.post(f"/api/fridges/{fid}/items", content='{"items":[{"what":"\\ud800","category":"bread"}]}',
               headers={**h, **JSON})
    assert r.status_code < 500, r.status_code


def test_input_nul_byte_does_not_crash(client):
    h, _ = _person(client, "nul")
    fid = _make_fridge(client, h)
    r = _no_500(client).post(f"/api/fridges/{fid}/items", json={"items": [_item("a\u0000b", "bread")]}, headers=h)
    assert r.status_code < 500
    assert _no_500(client).get(f"/api/fridges/{fid}").status_code == 200


def test_input_unknown_category_and_tags_and_duplicates(client):
    h, _ = _person(client, "cat")
    fid = _make_fridge(client, h)
    assert _add(client, h, fid, _item(category="meat")).status_code == 422
    assert _add(client, h, fid, _item(category="Bread")).status_code == 422
    assert _add(client, h, fid, _item(tags=["spicy"])).status_code == 422
    assert _add(client, h, fid, _item(tags=["' OR 1=1"])).status_code == 422
    assert _add(client, h, fid, _item(tags="vegan")).status_code == 422
    r = _add(client, h, fid, _item(tags=["vegan", "vegan", "halal"]))
    assert r.status_code == 201
    assert r.json()["items"][0]["tags"] == ["halal", "vegan"]


def test_input_bad_dates(client, clock):
    h, _ = _person(client, "dt")
    fid = _make_fridge(client, h)
    for bad in ("2026-02-30", "banana", "10/10/2026", "", 20261010, "0000-00-00", "9999-99-99"):
        assert _add(client, h, fid, _item(good_until=bad)).status_code == 422, bad
    far = _add(client, h, fid, _item(good_until="9999-12-31", category="packaged"))
    assert far.status_code == 201 and far.json()["items"][0]["good_until"] == (T0 + timedelta(days=365)).date().isoformat()


def test_input_goods_ignore_a_supplied_good_until_and_dont_validate_it(client):
    h, _ = _person(client, "gd")
    fid = _make_fridge(client, h, kind="pantry")
    r = _add(client, h, fid, _item("coat", "goods", good_until="2020-01-01"))
    assert r.status_code == 201 and r.json()["items"][0]["good_until"] is None


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity", '"abc"', '"NaN"', "[3]", "{}", "1e999", "-1e999"])
def test_input_weird_temperatures_are_422_not_500(client, raw):
    h, _ = _person(client, "tmp")
    fid = _make_fridge(client, h)
    r = _no_500(client).post(f"/api/fridges/{fid}/checks", content='{"kind":"temp","temp_c":%s}' % raw,
                             headers={**h, **JSON})
    assert r.status_code == 422, (raw, r.status_code, r.text[:200])
    assert client.get(f"/api/fridges/{fid}").json()["care"]["last_temp"] is None


@pytest.mark.parametrize("t,ok", [(-30, True), (-30.01, False), (30, True), (30.01, False), (-273, False), (1000, False)])
def test_input_temperature_range(client, t, ok):
    h, _ = _person(client, "rng")
    fid = _make_fridge(client, h)
    r = client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": t}, headers=h)
    assert (r.status_code == 201) == ok


def test_input_temp_out_of_range_rejected_even_on_non_temp_checks_or_ignored_safely(client):
    h, _ = _person(client, "rng2")
    fid = _make_fridge(client, h)
    r = client.post(f"/api/fridges/{fid}/checks", json={"kind": "clean", "temp_c": 9}, headers=h)
    assert r.status_code == 201 and r.json()["temp_c"] is None
    assert client.get(f"/api/fridges/{fid}").json()["temp_warning"] is False


def test_input_note_and_unknown_check_kind(client):
    h, _ = _person(client, "nt")
    fid = _make_fridge(client, h)
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "clean", "note": "n" * 200}, headers=h).status_code == 201
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "clean", "note": "n" * 201}, headers=h).status_code == 422
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "burn"}, headers=h).status_code == 422


def test_input_rules_injection_and_limits(client):
    h, _ = _person(client, "rl")
    fid = _make_fridge(client, h)
    for bad in ("not a list", [{"a": 1}], [["x"]], [1], ["x" * 121], ["r"] * 31):
        assert client.patch(f"/api/fridges/{fid}", json={"accepts": bad}, headers=h).status_code == 422, bad
    nasty = ['"], "injected": ["', "\\", "'; --"]
    r = client.patch(f"/api/fridges/{fid}", json={"accepts": nasty, "refuses": ["  ", "x"]}, headers=h)
    assert r.status_code == 200
    rules = r.json()["rules"]
    assert rules["accepts"] == nasty and rules["refuses"] == ["x"]
    assert list(r.json()["rules"]) == ["accepts", "refuses"]


def test_input_rules_null_clears_and_empty_table_has_no_rules(client):
    h, _ = _person(client, "rn")
    fid = _make_fridge(client, h)
    r = client.patch(f"/api/fridges/{fid}", json={"accepts": None}, headers=h)
    assert r.json()["rules"]["accepts"] == []
    t = _make_fridge(client, h, kind="table")
    assert client.get(f"/api/fridges/{t}").json()["rules"] == {"accepts": [], "refuses": []}


def test_input_create_validation(client):
    h, _ = _person(client, "cr")
    base = {"name": "n", "place": "p"}
    assert client.post("/api/fridges", json={**base, "kind": "bogus"}, headers=h).status_code == 422
    assert client.post("/api/fridges", json={"name": "n"}, headers=h).status_code == 422
    assert client.post("/api/fridges", json={**base, "name": "n" * 81}, headers=h).status_code == 422
    assert client.post("/api/fridges", json={**base, "place": "p" * 201}, headers=h).status_code == 422
    assert client.post("/api/fridges", json={**base, "hours": "h" * 121}, headers=h).status_code == 422
    assert client.post("/api/fridges", json={**base, "starts_at": "garbage"}, headers=h).status_code == 422


def test_input_status_cannot_be_set_at_create_or_to_unknown(client):
    h, _ = _person(client, "st")
    r = client.post("/api/fridges", json={"name": "n", "place": "p", "status": "closed"}, headers=h)
    assert r.json()["status"] == "open"
    fid = r.json()["id"]
    assert client.patch(f"/api/fridges/{fid}", json={"status": "ended"}, headers=h).status_code == 422
    assert client.patch(f"/api/fridges/{fid}", json={"status": None}, headers=h).status_code == 422


def test_input_hours_whitespace_only_is_stored_as_null(client):
    """Create with hours='   ' stores an empty string, while PATCH normalizes the same input
    to NULL. The two paths disagree."""
    h, _ = _person(client, "hrs")
    fid = _make_fridge(client, h, hours="   ")
    assert client.get(f"/api/fridges/{fid}").json()["hours"] in (None,)


def test_input_include_ended_param_variants(client):
    h, _ = _person(client, "ie")
    _make_fridge(client, h)
    c = _no_500(client)
    for v in ("1", "true", "0", "false"):
        assert c.get(f"/api/fridges?include_ended={v}").status_code == 200
    assert c.get("/api/fridges?include_ended=banana").status_code == 422


def test_input_id_path_values_are_inert(client):
    h, _ = _person(client, "ids")
    c = _no_500(client)
    for bad in ("' OR 1=1 --", "%27%20OR%201=1", "..%2f..%2fetc", "a" * 5000):
        assert c.get(f"/api/fridges/{bad}").status_code == 404


# ================================= TIME =======================================

def test_time_item_stays_through_good_until_day_and_expires_at_next_midnight(client, clock):
    h, _ = _person(client, "tm1")
    fid = _make_fridge(client, h)
    _add(client, h, fid, _item(good_until=(T0 + timedelta(days=1)).date().isoformat()))
    clock.tick(days=1, hours=14, minutes=59, seconds=59)  # 23:59:59 on good_until day
    b = client.get(f"/api/fridges/{fid}").json()
    assert len(b["items"]) == 1 and b["needs_clearing_count"] == 0
    clock.tick(seconds=1)
    b = client.get(f"/api/fridges/{fid}").json()
    assert b["items"] == [] and b["needs_clearing_count"] == 1
    assert len(client.get(f"/api/fridges/{fid}/clearing", headers=h).json()) == 1
    assert client.get("/api/fridges").json()[0]["in_count"] == 0


def test_time_default_good_until_is_today_plus_days(client):
    h, _ = _person(client, "tm2")
    fid = _make_fridge(client, h)
    for cat, days in (("produce", 4), ("bread", 3), ("dairy", 3), ("prepared", 2), ("packaged", 14), ("other", 2)):
        r = _add(client, h, fid, _item(category=cat))
        assert r.json()["items"][0]["good_until"] == (T0 + timedelta(days=days)).date().isoformat(), cat


@pytest.mark.parametrize("cat,mx", [("produce", 14), ("bread", 7), ("dairy", 21), ("prepared", 3), ("packaged", 365), ("other", 14)])
def test_time_clamp_exact_boundary(client, cat, mx):
    h, _ = _person(client, f"cl{cat}")
    fid = _make_fridge(client, h)
    ok = _add(client, h, fid, _item(category=cat, good_until=(T0 + timedelta(days=mx)).date().isoformat()))
    over = _add(client, h, fid, _item(category=cat, good_until=(T0 + timedelta(days=mx + 1)).date().isoformat()))
    cap = (T0 + timedelta(days=mx)).date().isoformat()
    assert ok.json()["items"][0]["good_until"] == cap
    assert over.json()["items"][0]["good_until"] == cap


def test_time_good_until_today_accepted_yesterday_refused(client):
    h, _ = _person(client, "tm3")
    fid = _make_fridge(client, h)
    assert _add(client, h, fid, _item(good_until=T0.date().isoformat())).status_code == 201
    assert _add(client, h, fid, _item(good_until=(T0 - timedelta(days=1)).date().isoformat())).status_code == 422


def test_time_stale_boundary_exactly_24h_is_not_stale_and_one_second_later_is(client, clock):
    h, _ = _person(client, "tm4")
    fid = _make_fridge(client, h)
    _add(client, h, fid, _item(category="packaged"))
    clock.tick(hours=24)
    assert client.get(f"/api/fridges/{fid}").json()["stale"] is False
    clock.tick(seconds=1)
    assert client.get(f"/api/fridges/{fid}").json()["stale"] is True
    assert client.get("/api/fridges").json()[0]["stale"] is True


def test_time_gone_check_and_clear_all_reset_staleness(client, clock):
    h, _ = _person(client, "tm5")
    fid = _make_fridge(client, h)
    iid = _add(client, h, fid, _item(category="packaged")).json()["items"][0]["id"]
    clock.tick(hours=30)
    assert client.get(f"/api/fridges/{fid}").json()["stale"] is True
    client.post(f"/api/fridges/{fid}/items/{iid}/gone", headers=h)
    assert client.get(f"/api/fridges/{fid}").json()["stale"] is False
    clock.tick(hours=30)
    client.post(f"/api/fridges/{fid}/checks", json={"kind": "clean"}, headers=h)
    assert client.get(f"/api/fridges/{fid}").json()["stale"] is False


def test_time_idempotent_gone_does_not_reset_staleness_or_gone_at(client, clock):
    h, _ = _person(client, "tm6")
    fid = _make_fridge(client, h)
    iid = _add(client, h, fid, _item(category="packaged")).json()["items"][0]["id"]
    client.post(f"/api/fridges/{fid}/items/{iid}/gone", headers=h)
    with _db(client) as conn:
        g1 = conn.execute("SELECT gone_at FROM fridge_items").fetchone()[0]
    clock.tick(hours=30)
    assert client.post(f"/api/fridges/{fid}/items/{iid}/gone", headers=h).json()["status"] == "gone"
    with _db(client) as conn:
        assert conn.execute("SELECT gone_at FROM fridge_items").fetchone()[0] == g1
    assert client.get(f"/api/fridges/{fid}").json()["stale"] is True


def test_time_gone_after_cleared_keeps_cleared(client):
    h, _ = _person(client, "tm7")
    fid = _make_fridge(client, h)
    iid = _add(client, h, fid, _item()).json()["items"][0]["id"]
    client.post(f"/api/fridges/{fid}/items/{iid}/clear", headers=h)
    assert client.post(f"/api/fridges/{fid}/items/{iid}/gone", headers=h).json()["status"] == "cleared"


def test_time_popup_ends_exactly_at_ends_at(client, clock):
    h, _ = _person(client, "tm8")
    fid = _make_fridge(client, h, kind="table", ends_at=(T0 + timedelta(hours=1)).isoformat())
    clock.tick(minutes=59, seconds=59)
    assert _add(client, h, fid, _item("x", "goods")).status_code == 201
    clock.tick(seconds=1)
    assert client.get(f"/api/fridges/{fid}").json()["status"] == "ended"
    assert _add(client, h, fid, _item("x", "goods")).status_code == 409
    assert all(f["id"] != fid for f in client.get("/api/fridges").json())
    assert any(f["id"] == fid for f in client.get("/api/fridges?include_ended=1").json())


def test_time_ended_wins_over_paused_status(client, clock):
    h, _ = _person(client, "tm9")
    fid = _make_fridge(client, h, kind="table", ends_at=(T0 + timedelta(hours=1)).isoformat())
    client.patch(f"/api/fridges/{fid}", json={"status": "paused"}, headers=h)
    clock.tick(hours=2)
    assert client.get(f"/api/fridges/{fid}").json()["status"] == "ended"


def test_time_ends_at_equal_to_now_or_equal_to_starts_is_422(client):
    h, _ = _person(client, "tm10")
    base = {"name": "n", "place": "p", "kind": "table"}
    assert client.post("/api/fridges", json={**base, "ends_at": T0.isoformat()}, headers=h).status_code == 422
    s = (T0 + timedelta(hours=2)).isoformat()
    assert client.post("/api/fridges", json={**base, "starts_at": s, "ends_at": s}, headers=h).status_code == 422
    assert client.post("/api/fridges", json={**base, "starts_at": s, "ends_at": (T0 + timedelta(hours=1)).isoformat()}, headers=h).status_code == 422


def test_time_timezone_offsets_are_normalised(client):
    h, _ = _person(client, "tm11")
    base = {"name": "n", "place": "p", "kind": "table"}
    # 09:30+05:00 is 04:30Z, before T0 (09:00Z): past.
    assert client.post("/api/fridges", json={**base, "ends_at": "2026-10-10T09:30:00+05:00"}, headers=h).status_code == 422
    # 10:00-02:00 is 12:00Z: future.
    r = client.post("/api/fridges", json={**base, "ends_at": "2026-10-10T10:00:00-02:00"}, headers=h)
    assert r.status_code == 201 and r.json()["ends_at"].startswith("2026-10-10T12:00:00")
    # Z suffix, and mixed offsets for start/end comparison
    r = client.post("/api/fridges", json={**base, "starts_at": "2026-10-10T12:00:00+02:00", "ends_at": "2026-10-10T10:30:00Z"}, headers=h)
    assert r.status_code == 201  # start 10:00Z < end 10:30Z


def test_time_upcoming_popup_may_take_items_before_it_starts(client):
    """design.md only blocks non-open and ended spots (409); it does not forbid dropping off
    before starts_at. Pinning the spec-literal behaviour: allowed."""
    h, _ = _person(client, "tm12")
    fid = _make_fridge(client, h, kind="table",
                       starts_at=(T0 + timedelta(days=1)).isoformat(), ends_at=(T0 + timedelta(days=2)).isoformat())
    assert _add(client, h, fid, _item("x", "goods")).status_code == 201


def test_time_patch_start_after_existing_end_is_422_and_end_can_be_cleared(client):
    h, _ = _person(client, "tm13")
    fid = _make_fridge(client, h, kind="table", ends_at=(T0 + timedelta(hours=5)).isoformat())
    assert client.patch(f"/api/fridges/{fid}", json={"starts_at": (T0 + timedelta(hours=6)).isoformat()}, headers=h).status_code == 422
    assert client.patch(f"/api/fridges/{fid}", json={"ends_at": None}, headers=h).json()["ends_at"] is None
    assert client.patch(f"/api/fridges/{fid}", json={"starts_at": "2026-10-10T10:00:00"}, headers=h).status_code == 200




def test_time_temp_warning_boundaries_and_non_temp_checks_do_not_clear_it(client, clock):
    h, _ = _person(client, "tm15")
    fid = _make_fridge(client, h)
    for t, warn in ((5.0, False), (5.01, True), (5.0, False)):
        clock.tick(minutes=1)
        client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": t}, headers=h)
        assert client.get(f"/api/fridges/{fid}").json()["temp_warning"] is warn, t
    client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": 9}, headers=h)
    for k in ("clean", "cleared_old", "problem"):
        client.post(f"/api/fridges/{fid}/checks", json={"kind": k}, headers=h)
    assert client.get(f"/api/fridges/{fid}").json()["temp_warning"] is True


def test_time_two_temp_checks_in_same_second_latest_wins(client):
    h, _ = _person(client, "tm16")
    fid = _make_fridge(client, h)
    client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": 9}, headers=h)
    client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": 3}, headers=h)
    b = client.get(f"/api/fridges/{fid}").json()
    assert b["temp_warning"] is False and b["care"]["last_temp"]["value"] == 3


def test_time_goods_never_expire_even_after_years(client, clock):
    h, _ = _person(client, "tm17")
    fid = _make_fridge(client, h, kind="pantry")
    _add(client, h, fid, _item("coat", "goods"))
    clock.tick(days=4000)
    b = client.get(f"/api/fridges/{fid}").json()
    assert len(b["items"]) == 1 and b["needs_clearing_count"] == 0
    assert client.get(f"/api/fridges/{fid}/clearing", headers=h).json() == []


def test_time_temp_warning_false_for_pantry_even_if_rows_exist(client):
    h, _ = _person(client, "tm18")
    fid = _make_fridge(client, h, kind="pantry")
    assert client.post(f"/api/fridges/{fid}/checks", json={"kind": "temp", "temp_c": 20}, headers=h).status_code == 422
    with _db(client) as conn:
        conn.execute("INSERT INTO fridge_checks (id,fridge_id,kind,temp_c,at) VALUES ('x',?,'temp',20,'2026-10-10T09:00:00+00:00')", (fid,))
        conn.commit()
    b = client.get(f"/api/fridges/{fid}").json()
    assert b["temp_warning"] is False


# =============================== RATE LIMIT ===================================

def test_rate_split_batches_cannot_bypass_the_cap(client, clock):
    h, _ = _person(client, "rl1")
    fid = _make_fridge(client, h)
    ok = 0
    for i in range(70):
        if _add(client, h, fid, _item(f"i{i}", "packaged")).status_code == 201:
            ok += 1
    assert ok == 60


def test_rate_over_budget_batch_is_all_or_nothing(client, clock):
    h, _ = _person(client, "rl2")
    fid = _make_fridge(client, h)
    for _ in range(2):
        _add(client, h, fid, *[_item(f"a{i}", "packaged") for i in range(20)])
    _add(client, h, fid, *[_item(f"b{i}", "packaged") for i in range(15)])  # 55
    r = _add(client, h, fid, *[_item(f"c{i}", "packaged") for i in range(10)])
    assert r.status_code == 429
    assert len(client.get(f"/api/fridges/{fid}").json()["items"]) == 55


def test_rate_budget_is_per_user_across_fridges_not_per_fridge(client, clock):
    h, _ = _person(client, "rl3")
    f1, f2 = _make_fridge(client, h), _make_fridge(client, h)
    for _ in range(3):
        assert _add(client, h, f1, *[_item(f"a{i}", "packaged") for i in range(20)]).status_code == 201
    assert _add(client, h, f2, _item()).status_code == 429


def test_rate_users_have_independent_budgets(client, clock):
    a, _ = _person(client, "rl4a")
    b, _ = _person(client, "rl4b")
    fid = _make_fridge(client, a)
    for _ in range(3):
        _add(client, a, fid, *[_item(f"a{i}", "packaged") for i in range(20)])
    assert _add(client, a, fid, _item()).status_code == 429
    assert _add(client, b, fid, _item()).status_code == 201


def test_rate_window_slides_exactly_at_one_hour(client, clock):
    h, _ = _person(client, "rl5")
    fid = _make_fridge(client, h)
    for _ in range(3):
        _add(client, h, fid, *[_item(f"a{i}", "packaged") for i in range(20)])
    clock.tick(minutes=59, seconds=59)
    assert _add(client, h, fid, _item()).status_code == 429
    clock.tick(seconds=1)
    assert _add(client, h, fid, _item()).status_code == 201


def test_rate_refused_requests_cost_nothing(client, clock):
    h, _ = _person(client, "rl6")
    fid = _make_fridge(client, h)
    paused = _make_fridge(client, h)
    client.patch(f"/api/fridges/{paused}", json={"status": "paused"}, headers=h)
    for _ in range(10):
        assert _add(client, h, paused, *[_item(f"p{i}", "packaged") for i in range(20)]).status_code == 409
        assert _add(client, h, fid, _item(good_until="2000-01-01")).status_code == 422
    for _ in range(3):
        assert _add(client, h, fid, *[_item(f"a{i}", "packaged") for i in range(20)]).status_code == 201


def test_rate_concurrent_requests_cannot_exceed_the_cap(client, clock):
    h, _ = _person(client, "rl7")
    fid = _make_fridge(client, h)
    codes = []
    lock = threading.Lock()

    def go(n):
        c = _no_500(client)
        r = c.post(f"/api/fridges/{fid}/items", json={"items": [_item(f"t{n}-{i}", "packaged") for i in range(20)]}, headers=h)
        with lock:
            codes.append(r.status_code)

    ts = [threading.Thread(target=go, args=(n,)) for n in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert codes.count(201) == 3 and codes.count(429) == 5, codes
    assert len(client.get(f"/api/fridges/{fid}").json()["items"]) == 60


def test_rate_other_user_session_for_same_person_shares_budget(client, clock):
    """Logging in again as the same person must not mint a new budget."""
    h1, uid = _person(client, "rl8")
    from tests.conftest import register_user
    tok2 = register_user(client, "rl8")
    h2 = {"Authorization": f"Bearer {tok2}", "X-CSRF-Token": client.csrf}
    fid = _make_fridge(client, h1)
    for _ in range(3):
        _add(client, h1, fid, *[_item(f"a{i}", "packaged") for i in range(20)])
    assert _add(client, h2, fid, _item()).status_code == 429


def test_rate_limiter_state_not_in_fridge_tables(client, clock):
    h, uid = _person(client, "rl9")
    fid = _make_fridge(client, h)
    _add(client, h, fid, _item())
    with _db(client) as conn:
        for t in ("fridge_items", "fridge_wants", "fridge_checks", "fridges"):
            assert uid not in json.dumps([tuple(r) for r in conn.execute(f"SELECT * FROM {t}")])
