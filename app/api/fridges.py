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
from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.auth.middleware import require_user_id
from app.database.db import get_db
from app.services import fridge_service as svc

router = APIRouter(prefix="/api/fridges", tags=["fridges"])

Category = Literal["produce", "bread", "dairy", "prepared", "packaged", "other", "goods"]
Kind = Literal["fridge", "pantry", "table"]
Tag = Literal["vegetarian", "vegan", "halal", "kosher", "gluten_free", "contains_nuts", "contains_dairy"]


# --- shared text handling ------------------------------------------------------
#
# Every fridge text field goes through these:
# - required text (what, name, place, want) is stripped and must not be blank;
# - optional text (hours, amount, note) is stripped and blank becomes NULL,
#   on create and on PATCH alike;
# - text holding a lone UTF-16 surrogate ("\ud800" in JSON) is refused with 422.
#   SQLite and the JSON encoder cannot encode it, so letting it through is a 500.

def Text(max_length: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)]


def _blank_to_none(v):
    return None if isinstance(v, str) and not v.strip() else v


def OptionalText(max_length: int):
    return Annotated[
        Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=max_length)]],
        BeforeValidator(_blank_to_none),
    ]


def _has_surrogate(s: str) -> bool:
    return any("\ud800" <= ch <= "\udfff" for ch in s)


def _scrub(value) -> bool:
    """Replace lone surrogates in place (dicts and lists); True if any were found."""
    found = False
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, v in list(items):
        if isinstance(v, str):
            if _has_surrogate(v):
                value[key] = v.encode("utf-8", "replace").decode("utf-8")
                found = True
        elif isinstance(v, (dict, list)):
            found = _scrub(v) or found
    return found


class FridgeBody(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _no_lone_surrogates(cls, data):
        # Scrub in place before refusing: the 422 echoes this same input back,
        # and it must be encodable or the error itself becomes a 500.
        if isinstance(data, (dict, list)) and _scrub(data):
            raise ValueError("text contains characters that aren't valid")
        return data


Rule = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
RuleList = Annotated[List[Rule], Field(max_length=30)]


def _clean_rules(v: Optional[List[str]]) -> Optional[List[str]]:
    return None if v is None else [s for s in v if s]


class CreateFridge(FridgeBody):
    name: Text(80)
    kind: Kind = "fridge"
    place: Text(200)
    hours: OptionalText(120) = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    accepts: Optional[RuleList] = None
    refuses: Optional[RuleList] = None

    @field_validator("accepts", "refuses")
    @classmethod
    def rules_ok(cls, v):
        return _clean_rules(v)


class UpdateFridge(FridgeBody):
    # kind is fixed at creation: turning a warm fridge into a "pantry" would
    # hide its temperature warning. Unknown fields are refused, not ignored.
    model_config = ConfigDict(extra="forbid")

    name: Optional[Text(80)] = None
    place: Optional[Text(200)] = None
    hours: OptionalText(120) = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    accepts: Optional[RuleList] = None
    refuses: Optional[RuleList] = None
    status: Optional[Literal["open", "paused", "closed"]] = None

    @field_validator("accepts", "refuses")
    @classmethod
    def rules_ok(cls, v):
        return _clean_rules(v)


class NewItem(FridgeBody):
    what: Text(80)
    amount: OptionalText(40) = None
    category: Category
    tags: List[Tag] = Field(default_factory=list)
    good_until: Optional[date] = None


class AddItems(FridgeBody):
    items: List[NewItem] = Field(min_length=1, max_length=svc.MAX_ITEMS_PER_CALL)


class NewCheck(FridgeBody):
    kind: Literal["clean", "temp", "cleared_old", "problem"]
    temp_c: Optional[float] = Field(default=None, ge=-30, le=30, allow_inf_nan=False)
    note: OptionalText(200) = None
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


class NewWant(FridgeBody):
    what: Text(80)


class NewKeeper(FridgeBody):
    user_id: Text(100)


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
        await get_db(), user_id, name=body.name, kind=body.kind, place=body.place,
        hours=body.hours, accepts=body.accepts, refuses=body.refuses,
        starts_at=body.starts_at, ends_at=body.ends_at,
    ))


@router.post("/{fridge_id}/items", status_code=201)
async def add_items(fridge_id: str, body: AddItems, user_id: str = Depends(require_user_id)):
    items = [i.model_dump() for i in body.items]
    added = await _run(svc.add_items(await get_db(), fridge_id, user_id, items))
    return {"items": added}


@router.post("/{fridge_id}/items/{item_id}/gone")
async def mark_gone(fridge_id: str, item_id: str, _: str = Depends(require_user_id)):
    # The caller is authenticated but nothing about them is passed on or stored.
    return await _run(svc.mark_gone(await get_db(), fridge_id, item_id))


@router.post("/{fridge_id}/items/{item_id}/clear")
async def mark_cleared(fridge_id: str, item_id: str, user_id: str = Depends(require_user_id)):
    """Anyone signed in may clear food past its date; anything still good is keeper-only."""
    return await _run(svc.mark_cleared(await get_db(), fridge_id, item_id, user_id))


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
        kind=body.kind, temp_c=body.temp_c, note=body.note,
    ))


@router.get("/{fridge_id}/checks")
async def recent_checks(fridge_id: str, _: str = Depends(require_user_id)):
    return await _run(svc.recent_checks(await get_db(), fridge_id))


# --- keepers -----------------------------------------------------------------

@router.patch("/{fridge_id}")
async def update_fridge(fridge_id: str, body: UpdateFridge, user_id: str = Depends(require_user_id)):
    changes = body.model_dump(exclude_unset=True)
    for key in ("name", "place", "status"):
        if key in changes and changes[key] is None:
            raise HTTPException(status_code=422, detail=f"{key} can't be empty")
    for key in ("accepts", "refuses"):
        if key in changes and changes[key] is None:
            changes[key] = []
    return await _run(svc.update_fridge(await get_db(), fridge_id, user_id, changes))


@router.post("/{fridge_id}/wants", status_code=201)
async def add_want(fridge_id: str, body: NewWant, user_id: str = Depends(require_user_id)):
    return await _run(svc.add_want(await get_db(), fridge_id, user_id, body.what))


@router.post("/{fridge_id}/wants/{want_id}/done")
async def finish_want(fridge_id: str, want_id: str, user_id: str = Depends(require_user_id)):
    return await _run(svc.finish_want(await get_db(), fridge_id, want_id, user_id))


@router.post("/{fridge_id}/keepers")
async def add_keeper(fridge_id: str, body: NewKeeper, user_id: str = Depends(require_user_id)):
    return await _run(svc.add_keeper(await get_db(), fridge_id, user_id, body.user_id))
