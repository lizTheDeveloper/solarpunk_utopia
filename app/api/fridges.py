"""Community fridge API.

Public (no account): the list of fridges and one fridge's contents. A fridge
is on the street; reading it creates no record about anyone, and the public
views carry no user ids or names.

Signed in: add what you dropped off, mark things taken or cleared, log care.
Keepers: edit house rules and hours, pause the fridge, manage wants and keepers.

Taking food never records who took it. Items have no author.
"""
import math
from datetime import date, datetime
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.auth.middleware import require_user_id
from app.database.db import get_db
from app.services import fridge_service as svc

router = APIRouter(prefix="/api/fridges", tags=["fridges"])

Category = Literal["produce", "bread", "dairy", "prepared", "packaged", "other", "goods"]
Kind = Literal["fridge", "pantry", "table"]
Tag = Literal["vegetarian", "vegan", "halal", "kosher", "gluten_free", "contains_nuts", "contains_dairy"]
RuleList = List[str]


def _clean_rules(v: Optional[RuleList]) -> Optional[RuleList]:
    if v is None:
        return v
    if len(v) > 30:
        raise ValueError("at most 30 rules")
    out = [s.strip() for s in v if s and s.strip()]
    if any(len(s) > 120 for s in out):
        raise ValueError("each rule is at most 120 characters")
    return out


class CreateFridge(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Kind = "fridge"
    place: str = Field(min_length=1, max_length=200)
    hours: Optional[str] = Field(default=None, max_length=120)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    accepts: Optional[RuleList] = None
    refuses: Optional[RuleList] = None

    @field_validator("accepts", "refuses")
    @classmethod
    def rules_ok(cls, v):
        return _clean_rules(v)


class UpdateFridge(BaseModel):
    # kind is fixed at creation: turning a warm fridge into a "pantry" would
    # hide its temperature warning. Unknown fields are refused, not ignored.
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    place: Optional[str] = Field(default=None, min_length=1, max_length=200)
    hours: Optional[str] = Field(default=None, max_length=120)
    accepts: Optional[RuleList] = None
    refuses: Optional[RuleList] = None
    status: Optional[Literal["open", "paused", "closed"]] = None

    @field_validator("accepts", "refuses")
    @classmethod
    def rules_ok(cls, v):
        return _clean_rules(v)


class NewItem(BaseModel):
    what: str = Field(min_length=1, max_length=80)
    amount: Optional[str] = Field(default=None, max_length=40)
    category: Category
    tags: List[Tag] = Field(default_factory=list)
    good_until: Optional[date] = None


class AddItems(BaseModel):
    items: List[NewItem] = Field(min_length=1, max_length=svc.MAX_ITEMS_PER_CALL)


class NewCheck(BaseModel):
    kind: Literal["clean", "temp", "cleared_old", "problem"]
    temp_c: Optional[float] = Field(default=None, ge=-30, le=30, allow_inf_nan=False)
    note: Optional[str] = Field(default=None, max_length=200)
    anonymous: bool = False

    @field_validator("temp_c", mode="before")
    @classmethod
    def _finite(cls, v):
        # NaN / Infinity would be refused anyway, but the 422 echoes the input
        # and JSON can't carry NaN, so the error itself would become a 500.
        if isinstance(v, float) and not math.isfinite(v):
            return "not a number"
        return v

    @model_validator(mode="after")
    def _temp_needs_a_reading(self):
        if self.kind == "temp" and self.temp_c is None:
            raise ValueError("a temperature check needs temp_c")
        return self


class NewWant(BaseModel):
    what: str = Field(min_length=1, max_length=80)


class NewKeeper(BaseModel):
    user_id: str = Field(min_length=1, max_length=100)


async def _run(coro):
    try:
        return await coro
    except svc.FridgeError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)


# --- public ------------------------------------------------------------------

@router.get("")
async def list_fridges(include_ended: bool = False):
    """Sharing spots. Pop-ups that have ended are left out unless include_ended=1."""
    return await svc.list_fridges(await get_db(), include_ended=include_ended)


@router.get("/{fridge_id}")
async def get_fridge(fridge_id: str):
    return await _run(svc.get_fridge(await get_db(), fridge_id))


# --- signed in ---------------------------------------------------------------

@router.post("", status_code=201)
async def create_fridge(body: CreateFridge, user_id: str = Depends(require_user_id)):
    return await _run(svc.create_fridge(
        await get_db(), user_id, name=body.name.strip(), kind=body.kind, place=body.place.strip(),
        hours=body.hours.strip() if body.hours else None, accepts=body.accepts, refuses=body.refuses,
        starts_at=body.starts_at, ends_at=body.ends_at,
    ))


@router.post("/{fridge_id}/items", status_code=201)
async def add_items(fridge_id: str, body: AddItems, user_id: str = Depends(require_user_id)):
    items = [i.model_dump() for i in body.items]
    for i in items:
        i["what"] = i["what"].strip()
    added = await _run(svc.add_items(await get_db(), fridge_id, user_id, items))
    return {"items": added}


@router.post("/{fridge_id}/items/{item_id}/gone")
async def mark_gone(fridge_id: str, item_id: str, _: str = Depends(require_user_id)):
    # The caller is authenticated but nothing about them is passed on or stored.
    return await _run(svc.mark_gone(await get_db(), fridge_id, item_id))


@router.post("/{fridge_id}/items/{item_id}/clear")
async def mark_cleared(fridge_id: str, item_id: str, _: str = Depends(require_user_id)):
    return await _run(svc.mark_cleared(await get_db(), fridge_id, item_id))


@router.get("/{fridge_id}/clearing")
async def needs_clearing(fridge_id: str, _: str = Depends(require_user_id)):
    return await _run(svc.needs_clearing(await get_db(), fridge_id))


@router.get("/{fridge_id}/keeper")
async def am_i_keeper(fridge_id: str, user_id: str = Depends(require_user_id)):
    """Whether the caller keeps this fridge, so the page knows to show keeper tools."""
    db = await get_db()
    await _run(svc._fridge_row(db, fridge_id))
    return {"is_keeper": await svc.is_keeper(db, fridge_id, user_id)}


@router.post("/{fridge_id}/checks", status_code=201)
async def log_check(fridge_id: str, body: NewCheck, user_id: str = Depends(require_user_id)):
    return await _run(svc.log_check(
        await get_db(), fridge_id, None if body.anonymous else user_id,
        kind=body.kind, temp_c=body.temp_c, note=body.note.strip() if body.note else None,
    ))


@router.get("/{fridge_id}/checks")
async def recent_checks(fridge_id: str, _: str = Depends(require_user_id)):
    return await _run(svc.recent_checks(await get_db(), fridge_id))


# --- keepers -----------------------------------------------------------------

@router.patch("/{fridge_id}")
async def update_fridge(fridge_id: str, body: UpdateFridge, user_id: str = Depends(require_user_id)):
    changes = body.model_dump(exclude_unset=True)
    for key in ("name", "place"):
        if key in changes and changes[key] is None:
            raise HTTPException(status_code=422, detail=f"{key} can't be empty")
        if changes.get(key):
            changes[key] = changes[key].strip()
    if "status" in changes and changes["status"] is None:
        raise HTTPException(status_code=422, detail="status can't be empty")
    for key in ("accepts", "refuses"):
        if key in changes and changes[key] is None:
            changes[key] = []
    if changes.get("hours") is not None:
        changes["hours"] = changes["hours"].strip() or None
    return await _run(svc.update_fridge(await get_db(), fridge_id, user_id, changes))


@router.post("/{fridge_id}/wants", status_code=201)
async def add_want(fridge_id: str, body: NewWant, user_id: str = Depends(require_user_id)):
    return await _run(svc.add_want(await get_db(), fridge_id, user_id, body.what.strip()))


@router.post("/{fridge_id}/wants/{want_id}/done")
async def finish_want(fridge_id: str, want_id: str, user_id: str = Depends(require_user_id)):
    return await _run(svc.finish_want(await get_db(), fridge_id, want_id, user_id))


@router.post("/{fridge_id}/keepers")
async def add_keeper(fridge_id: str, body: NewKeeper, user_id: str = Depends(require_user_id)):
    return await _run(svc.add_keeper(await get_db(), fridge_id, user_id, body.user_id))
