"""Community fridge service.

A fridge is a physical commons: someone leaves food, someone else takes it,
nobody pays and nobody asks. This module keeps track of what is in the
fridge, how fresh it is, and the care that keeps it running.

What we refuse to record (see openspec/changes/feature-community-fridge):
- who took food: marking an item gone stores nothing about the caller;
- who dropped food off: items have no author.

The per-person rate limit on drop-offs lives only in this process's memory.
Its key (the user id) is never written to the database.

All times are UTC ISO strings. ``utcnow`` is the single source of "now" so
tests can move the clock.
"""
from __future__ import annotations

import json
import uuid
from collections import deque
from datetime import date, datetime, timedelta, timezone
from typing import Deque, Dict, Iterable, List, Optional

import aiosqlite

CATEGORIES = ("produce", "bread", "dairy", "prepared", "packaged", "other")
TAGS = ("vegetarian", "vegan", "halal", "kosher", "gluten_free", "contains_nuts", "contains_dairy")
STATUSES = ("open", "paused", "closed")
CHECK_KINDS = ("clean", "temp", "cleared_old", "problem")

# category -> (default days, maximum days), counted from when the item is added
FRESHNESS = {
    "produce": (4, 14),
    "bread": (3, 7),
    "dairy": (3, 21),
    "prepared": (2, 3),
    "packaged": (14, 365),
    "other": (2, 14),
}

DEFAULT_ACCEPTS = [
    "fresh fruit and vegetables",
    "bread and baked goods",
    "sealed packaged food",
    "labeled and dated home-cooked meals",
    "drinks (no alcohol)",
]
DEFAULT_REFUSES = [
    "raw meat or fish",
    "alcohol",
    "opened or half-eaten food",
    "anything past its date",
    "home-canned food",
]

WARM_C = 5.0
STALE_AFTER = timedelta(hours=24)
RATE_LIMIT_ITEMS = 60
RATE_LIMIT_WINDOW = timedelta(hours=1)
MAX_ITEMS_PER_CALL = 20


def utcnow() -> datetime:
    """The current time in UTC. Tests monkeypatch this."""
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class FridgeError(Exception):
    status = 400

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class NotFound(FridgeError):
    status = 404


class Forbidden(FridgeError):
    status = 403


class Conflict(FridgeError):
    status = 409


class Invalid(FridgeError):
    status = 422


class RateLimited(FridgeError):
    status = 429


# --- in-memory rate limiter (never persisted) --------------------------------

_drop_offs: Dict[str, Deque[datetime]] = {}


def reset_rate_limiter() -> None:
    _drop_offs.clear()


def _take_rate_budget(key: str, count: int) -> None:
    now = utcnow()
    window = _drop_offs.setdefault(key, deque())
    while window and now - window[0] >= RATE_LIMIT_WINDOW:
        window.popleft()
    if len(window) + count > RATE_LIMIT_ITEMS:
        raise RateLimited(
            f"That's a lot of food in one hour (limit {RATE_LIMIT_ITEMS} items). Try again a little later."
        )
    window.extend([now] * count)


# --- freshness ---------------------------------------------------------------

def resolve_good_until(category: str, given: Optional[date], now: datetime) -> date:
    """Default by category; a donor's date is clamped to the maximum and may not be in the past."""
    default_days, max_days = FRESHNESS[category]
    today = now.astimezone(timezone.utc).date()
    if given is None:
        return today + timedelta(days=default_days)
    if given < today:
        raise Invalid("The good-until date is already past. Food past its date can't go in the fridge.")
    return min(given, today + timedelta(days=max_days))


def _is_expired(good_until: str, now: datetime) -> bool:
    return date.fromisoformat(good_until) < now.astimezone(timezone.utc).date()


# --- reads -------------------------------------------------------------------

async def _fridge_row(db: aiosqlite.Connection, fridge_id: str):
    cur = await db.execute("SELECT * FROM fridges WHERE id = ?", (fridge_id,))
    row = await cur.fetchone()
    if row is None:
        raise NotFound("No fridge with that id")
    return row


def _item_public(row) -> dict:
    return {
        "id": row["id"],
        "what": row["what"],
        "amount": row["amount"],
        "category": row["category"],
        "tags": json.loads(row["tags"] or "[]"),
        "good_until": row["good_until"],
        "added_at": row["added_at"],
    }


async def _in_items(db: aiosqlite.Connection, fridge_id: str):
    cur = await db.execute(
        "SELECT * FROM fridge_items WHERE fridge_id = ? AND status = 'in' "
        "ORDER BY added_at DESC, rowid DESC",
        (fridge_id,),
    )
    return await cur.fetchall()


async def _last_check(db: aiosqlite.Connection, fridge_id: str, kind: str):
    cur = await db.execute(
        "SELECT kind, temp_c, at FROM fridge_checks WHERE fridge_id = ? AND kind = ? "
        "ORDER BY at DESC, rowid DESC LIMIT 1",
        (fridge_id, kind),
    )
    return await cur.fetchone()


async def _last_update(db: aiosqlite.Connection, fridge) -> str:
    cur = await db.execute(
        """SELECT MAX(t) FROM (
               SELECT MAX(added_at) AS t FROM fridge_items WHERE fridge_id = :f
               UNION ALL SELECT MAX(gone_at) FROM fridge_items WHERE fridge_id = :f
               UNION ALL SELECT MAX(at) FROM fridge_checks WHERE fridge_id = :f
           )""",
        {"f": fridge["id"]},
    )
    row = await cur.fetchone()
    return row[0] or fridge["created_at"]


async def _summary(db: aiosqlite.Connection, fridge, now: datetime) -> dict:
    rows = await _in_items(db, fridge["id"])
    fresh = [r for r in rows if not _is_expired(r["good_until"], now)]
    last_update = await _last_update(db, fridge)
    last_temp = await _last_check(db, fridge["id"], "temp")
    return {
        "id": fridge["id"],
        "name": fridge["name"],
        "place": fridge["place"],
        "hours": fridge["hours"],
        "status": fridge["status"],
        "in_count": len(fresh),
        "last_update": last_update,
        "stale": now - _parse(last_update) > STALE_AFTER,
        "temp_warning": bool(last_temp and last_temp["temp_c"] is not None and last_temp["temp_c"] > WARM_C),
        "_rows": rows,
        "_fresh": fresh,
        "_last_temp": last_temp,
    }


def _strip(summary: dict) -> dict:
    return {k: v for k, v in summary.items() if not k.startswith("_")}


async def list_fridges(db: aiosqlite.Connection) -> List[dict]:
    now = utcnow()
    cur = await db.execute("SELECT * FROM fridges ORDER BY name COLLATE NOCASE, created_at")
    return [_strip(await _summary(db, f, now)) for f in await cur.fetchall()]


async def get_fridge(db: aiosqlite.Connection, fridge_id: str) -> dict:
    """The public view: no user ids or names anywhere."""
    now = utcnow()
    fridge = await _fridge_row(db, fridge_id)
    s = await _summary(db, fridge, now)
    cur = await db.execute(
        "SELECT id, what, added_at FROM fridge_wants WHERE fridge_id = ? AND done_at IS NULL "
        "ORDER BY added_at, rowid",
        (fridge_id,),
    )
    wants = [dict(id=r["id"], what=r["what"], added_at=r["added_at"]) for r in await cur.fetchall()]
    last_clean = await _last_check(db, fridge_id, "clean")
    last_cleared = await _last_check(db, fridge_id, "cleared_old")
    last_temp = s["_last_temp"]
    view = _strip(s)
    view.update(
        created_at=fridge["created_at"],
        rules={"accepts": json.loads(fridge["accepts"]), "refuses": json.loads(fridge["refuses"])},
        items=[_item_public(r) for r in s["_fresh"]],
        wants=wants,
        care={
            "last_clean": last_clean["at"] if last_clean else None,
            "last_temp": {"value": last_temp["temp_c"], "at": last_temp["at"]} if last_temp else None,
            "last_cleared_old": last_cleared["at"] if last_cleared else None,
        },
        needs_clearing_count=len(s["_rows"]) - len(s["_fresh"]),
    )
    return view


async def needs_clearing(db: aiosqlite.Connection, fridge_id: str) -> List[dict]:
    now = utcnow()
    await _fridge_row(db, fridge_id)
    return [_item_public(r) for r in await _in_items(db, fridge_id) if _is_expired(r["good_until"], now)]


async def is_keeper(db: aiosqlite.Connection, fridge_id: str, user_id: str) -> bool:
    cur = await db.execute(
        "SELECT 1 FROM fridge_keepers WHERE fridge_id = ? AND user_id = ?", (fridge_id, user_id)
    )
    return await cur.fetchone() is not None


async def _require_keeper(db: aiosqlite.Connection, fridge_id: str, user_id: str) -> None:
    await _fridge_row(db, fridge_id)
    if not await is_keeper(db, fridge_id, user_id):
        raise Forbidden("Only this fridge's keepers can do that")


async def recent_checks(db: aiosqlite.Connection, fridge_id: str, limit: int = 50) -> List[dict]:
    """Recent care for signed-in members, with first names (or "someone")."""
    await _fridge_row(db, fridge_id)
    cur = await db.execute(
        """SELECT c.id, c.kind, c.temp_c, c.note, c.at, u.name AS by_name
           FROM fridge_checks c LEFT JOIN users u ON u.id = c.by_user_id
           WHERE c.fridge_id = ? ORDER BY c.at DESC, c.rowid DESC LIMIT ?""",
        (fridge_id, limit),
    )
    out = []
    for r in await cur.fetchall():
        name = (r["by_name"] or "").strip()
        out.append({
            "id": r["id"],
            "kind": r["kind"],
            "temp_c": r["temp_c"],
            "note": r["note"],
            "at": r["at"],
            "by": name.split()[0] if name else "someone",
        })
    return out


# --- writes ------------------------------------------------------------------

async def create_fridge(db: aiosqlite.Connection, user_id: str, *, name: str, place: str,
                        hours: Optional[str], accepts: Optional[List[str]],
                        refuses: Optional[List[str]]) -> dict:
    now = _iso(utcnow())
    fridge_id = str(uuid.uuid4())
    await db.execute(
        "INSERT INTO fridges (id, name, place, hours, accepts, refuses, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
        (fridge_id, name, place, hours,
         json.dumps(DEFAULT_ACCEPTS if accepts is None else accepts),
         json.dumps(DEFAULT_REFUSES if refuses is None else refuses), now),
    )
    await db.execute(
        "INSERT INTO fridge_keepers (fridge_id, user_id, added_at) VALUES (?, ?, ?)",
        (fridge_id, user_id, now),
    )
    await db.commit()
    return await get_fridge(db, fridge_id)


async def update_fridge(db: aiosqlite.Connection, fridge_id: str, user_id: str, changes: dict) -> dict:
    await _require_keeper(db, fridge_id, user_id)
    cols = {}
    for key in ("name", "place", "hours", "status"):
        if key in changes:
            cols[key] = changes[key]
    for key in ("accepts", "refuses"):
        if key in changes:
            cols[key] = json.dumps(changes[key])
    if cols:
        assignments = ", ".join(f"{k} = ?" for k in cols)
        await db.execute(f"UPDATE fridges SET {assignments} WHERE id = ?", (*cols.values(), fridge_id))
        await db.commit()
    return await get_fridge(db, fridge_id)


async def add_items(db: aiosqlite.Connection, fridge_id: str, rate_key: str,
                    items: Iterable[dict]) -> List[dict]:
    """Add what someone dropped off. ``rate_key`` is used only by the in-memory limiter."""
    items = list(items)
    fridge = await _fridge_row(db, fridge_id)
    if fridge["status"] != "open":
        raise Conflict("This fridge isn't taking food right now")
    now = utcnow()
    resolved = [resolve_good_until(i["category"], i.get("good_until"), now) for i in items]
    _take_rate_budget(rate_key, len(items))
    added_at = _iso(now)
    ids = []
    for item, good_until in zip(items, resolved):
        item_id = str(uuid.uuid4())
        ids.append(item_id)
        await db.execute(
            "INSERT INTO fridge_items (id, fridge_id, what, amount, category, tags, good_until, status, added_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'in', ?)",
            (item_id, fridge_id, item["what"], item.get("amount"), item["category"],
             json.dumps(sorted(set(item.get("tags") or []))), good_until.isoformat(), added_at),
        )
    await db.commit()
    placeholders = ",".join("?" * len(ids))
    cur = await db.execute(f"SELECT * FROM fridge_items WHERE id IN ({placeholders}) ORDER BY rowid", ids)
    return [_item_public(r) for r in await cur.fetchall()]


async def _set_item_status(db: aiosqlite.Connection, fridge_id: str, item_id: str, status: str) -> dict:
    """Move an item out of the fridge. Records only the time, nothing about who."""
    await _fridge_row(db, fridge_id)
    cur = await db.execute(
        "SELECT status FROM fridge_items WHERE id = ? AND fridge_id = ?", (item_id, fridge_id)
    )
    row = await cur.fetchone()
    if row is None:
        raise NotFound("No such item in this fridge")
    if row["status"] == "in":
        await db.execute(
            "UPDATE fridge_items SET status = ?, gone_at = ? WHERE id = ? AND status = 'in'",
            (status, _iso(utcnow()), item_id),
        )
        await db.commit()
        return {"id": item_id, "status": status}
    return {"id": item_id, "status": row["status"]}


async def mark_gone(db: aiosqlite.Connection, fridge_id: str, item_id: str) -> dict:
    return await _set_item_status(db, fridge_id, item_id, "gone")


async def mark_cleared(db: aiosqlite.Connection, fridge_id: str, item_id: str) -> dict:
    return await _set_item_status(db, fridge_id, item_id, "cleared")


async def log_check(db: aiosqlite.Connection, fridge_id: str, by_user_id: Optional[str], *,
                    kind: str, temp_c: Optional[float], note: Optional[str]) -> dict:
    await _fridge_row(db, fridge_id)
    check_id = str(uuid.uuid4())
    at = _iso(utcnow())
    await db.execute(
        "INSERT INTO fridge_checks (id, fridge_id, kind, temp_c, note, by_user_id, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (check_id, fridge_id, kind, temp_c if kind == "temp" else None, note, by_user_id, at),
    )
    await db.commit()
    return {"id": check_id, "kind": kind, "temp_c": temp_c if kind == "temp" else None, "note": note, "at": at}


async def add_want(db: aiosqlite.Connection, fridge_id: str, user_id: str, what: str) -> dict:
    await _require_keeper(db, fridge_id, user_id)
    want_id = str(uuid.uuid4())
    at = _iso(utcnow())
    await db.execute(
        "INSERT INTO fridge_wants (id, fridge_id, what, added_at) VALUES (?, ?, ?, ?)",
        (want_id, fridge_id, what, at),
    )
    await db.commit()
    return {"id": want_id, "what": what, "added_at": at}


async def finish_want(db: aiosqlite.Connection, fridge_id: str, want_id: str, user_id: str) -> dict:
    await _require_keeper(db, fridge_id, user_id)
    cur = await db.execute(
        "SELECT done_at FROM fridge_wants WHERE id = ? AND fridge_id = ?", (want_id, fridge_id)
    )
    row = await cur.fetchone()
    if row is None:
        raise NotFound("No such want for this fridge")
    if row["done_at"] is None:
        await db.execute("UPDATE fridge_wants SET done_at = ? WHERE id = ?", (_iso(utcnow()), want_id))
        await db.commit()
    return {"id": want_id, "done": True}


async def add_keeper(db: aiosqlite.Connection, fridge_id: str, user_id: str, new_keeper_id: str) -> dict:
    await _require_keeper(db, fridge_id, user_id)
    cur = await db.execute("SELECT 1 FROM users WHERE id = ?", (new_keeper_id,))
    if await cur.fetchone() is None:
        raise NotFound("No such person")
    await db.execute(
        "INSERT OR IGNORE INTO fridge_keepers (fridge_id, user_id, added_at) VALUES (?, ?, ?)",
        (fridge_id, new_keeper_id, _iso(utcnow())),
    )
    await db.commit()
    return {"keeper": True}
