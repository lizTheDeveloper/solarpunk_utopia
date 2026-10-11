"""Exchanges API Endpoints"""

from fastapi import APIRouter, HTTPException, Depends
from datetime import datetime
import uuid
from typing import Optional

from ...models.vf.exchange import Exchange, ExchangeStatus
from ...models.vf.event import Event, EventAction
from ...models.vf.match import Match
from ...models.requests.vf_objects import ExchangeCreate
from ...database import get_database
from ...repositories.vf.exchange_repo import ExchangeRepository
from ...repositories.vf.event_repo import EventRepository
from ...repositories.vf.listing_repo import ListingRepository
from ...services.vf_bundle_publisher import VFBundlePublisher
from ...auth.middleware import require_auth
from ...auth.models import User
from .listings import ensure_user_agent, user_name

router = APIRouter(prefix="/vf/exchanges", tags=["exchanges"])


def find_exchange_for_match(db, match_id: str) -> Optional[Exchange]:
    """Existing exchange created from a match, if any."""
    row = db.conn.execute(
        "SELECT * FROM exchanges WHERE match_id = ?", (match_id,)
    ).fetchone()
    return Exchange.from_dict(row) if row else None


async def create_exchange_from_match(db, match: Match) -> Optional[Exchange]:
    """
    Create the exchange for an accepted match, from real listing data.

    Returns None when the referenced listing is gone (nothing to exchange)
    - an exchange is never fabricated without its resource.
    """
    if find_exchange_for_match(db, match.id) is not None:
        return None

    listing_repo = ListingRepository(db.conn)
    listing = None
    for listing_id in (match.offer_id, match.need_id):
        if listing_id:
            listing = listing_repo.find_by_id(listing_id)
            if listing:
                break
    if not listing:
        return None

    for user_id in (match.provider_id, match.receiver_id):
        name = await user_name(user_id)
        if name:
            ensure_user_agent(db.conn, user_id, name)

    exchange = Exchange(
        id=f"exchange:{uuid.uuid4()}",
        match_id=match.id,
        provider_id=match.provider_id,
        receiver_id=match.receiver_id,
        resource_spec_id=listing.resource_spec_id,
        quantity=match.proposed_quantity if match.proposed_quantity else listing.quantity,
        unit=match.proposed_unit or listing.unit,
        location_id=listing.location_id,
        status=ExchangeStatus.PLANNED,
        notes=listing.description,
        community_id=match.community_id,
        created_at=datetime.now(),
        author=match.author,
    )

    exchange_repo = ExchangeRepository(db.conn)
    created = exchange_repo.create(exchange)

    publisher = VFBundlePublisher()
    publisher.publish_vf_object(created, "Exchange")

    return created


async def _enrich_exchange(db, exchange: Exchange) -> dict:
    """Exchange dict plus the display data the UI renders (names, spec, events)."""
    data = exchange.to_dict()

    spec_row = db.conn.execute(
        "SELECT name FROM resource_specs WHERE id = ?", (exchange.resource_spec_id,)
    ).fetchone()
    spec_name = spec_row["name"] if spec_row else None
    if spec_name:
        data["resource_specification"] = {"id": exchange.resource_spec_id, "name": spec_name}

    data["provider"] = {"id": exchange.provider_id, "name": await user_name(exchange.provider_id)}
    data["receiver"] = {"id": exchange.receiver_id, "name": await user_name(exchange.receiver_id)}

    event_repo = EventRepository(db.conn)
    data["events"] = [e.to_dict() for e in event_repo.find_by_exchange(exchange.id)]

    if spec_name:
        data["name"] = f"{spec_name} - {exchange.quantity:g} {exchange.unit}"
    else:
        data["name"] = "Exchange"

    return data


@router.get("/", response_model=dict)
async def get_exchanges(status: str = None, agent_id: str = None):
    """Get all exchanges, optionally filtered by status or agent"""
    try:
        db = get_database()
        db.connect()
        exchange_repo = ExchangeRepository(db.conn)

        if agent_id:
            exchanges = exchange_repo.find_by_agent(agent_id)
        else:
            exchanges = exchange_repo.find_all()
            # Filter by status if provided
            if status:
                exchanges = [e for e in exchanges if e.status.value == status]

        enriched = []
        for exchange in exchanges:
            enriched.append(await _enrich_exchange(db, exchange))

        db.close()

        return {
            "exchanges": enriched,
            "count": len(enriched)
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/", response_model=dict)
async def create_exchange(exchange_data: ExchangeCreate):
    """
    Create a new exchange (from accepted match).

    GAP-43: Now uses Pydantic validation model.

    Validates:
    - Required fields present (name)
    - Field types correct
    - String lengths reasonable
    """
    try:
        # Convert validated Pydantic model to dict
        data = exchange_data.model_dump()

        data["id"] = f"exchange:{uuid.uuid4()}"
        data["created_at"] = datetime.now().isoformat()

        exchange = Exchange.from_dict(data)

        db = get_database()
        db.connect()
        exchange_repo = ExchangeRepository(db.conn)
        created_exchange = exchange_repo.create(exchange)

        publisher = VFBundlePublisher()
        bundle = publisher.publish_vf_object(created_exchange, "Exchange")

        db.close()

        return {
            "status": "created",
            "exchange": created_exchange.to_dict(),
            "bundle_id": bundle["bundleId"]
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/upcoming", response_model=dict)
async def get_upcoming_exchanges(agent_id: str = None):
    """Get upcoming exchanges"""
    try:
        db = get_database()
        db.connect()
        exchange_repo = ExchangeRepository(db.conn)
        exchanges = exchange_repo.find_upcoming(agent_id=agent_id)

        enriched = []
        for exchange in exchanges:
            enriched.append(await _enrich_exchange(db, exchange))

        db.close()

        return {
            "exchanges": enriched,
            "count": len(enriched)
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{exchange_id}/events", response_model=dict)
async def get_exchange_events(exchange_id: str):
    """Get all events recorded for this exchange"""
    try:
        db = get_database()
        db.connect()
        event_repo = EventRepository(db.conn)
        events = event_repo.find_by_exchange(exchange_id)
        db.close()

        return {
            "events": [e.to_dict() for e in events],
            "count": len(events)
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch("/{exchange_id}/complete", response_model=dict)
async def complete_exchange(
    exchange_id: str,
    current_user: User = Depends(require_auth)
):
    """
    Mark exchange as completed by the authenticated party.

    Records a real transfer event from the exchange's own data
    (its resource, quantity, unit and parties) - never a placeholder.

    Note: Anti-Reputation Capitalism - we no longer track dollar values.
    The exchange is the celebration. The gift is the point.
    """
    try:
        db = get_database()
        db.connect()
        exchange_repo = ExchangeRepository(db.conn)
        event_repo = EventRepository(db.conn)

        exchange = exchange_repo.find_by_id(exchange_id)
        if not exchange:
            db.close()
            raise HTTPException(status_code=404, detail="Exchange not found")

        if exchange.status == ExchangeStatus.COMPLETED:
            db.close()
            raise HTTPException(status_code=400, detail="Exchange is already complete")
        if exchange.status == ExchangeStatus.CANCELLED:
            db.close()
            raise HTTPException(status_code=400, detail="Exchange was cancelled")

        is_provider = exchange.provider_id == current_user.id
        is_receiver = exchange.receiver_id == current_user.id
        if not is_provider and not is_receiver:
            db.close()
            raise HTTPException(status_code=403, detail="Not authorized")

        already = exchange.provider_completed if is_provider else exchange.receiver_completed
        if already:
            db.close()
            raise HTTPException(status_code=400, detail="You already confirmed this exchange")

        # Record a real transfer event from the exchange's own data
        other_id = exchange.receiver_id if is_provider else exchange.provider_id
        ensure_user_agent(db.conn, current_user.id, current_user.name)
        other_name = await user_name(other_id)
        if other_name:
            ensure_user_agent(db.conn, other_id, other_name)

        now = datetime.now()
        event = Event(
            id=f"event:{uuid.uuid4()}",
            action=EventAction.TRANSFER,
            agent_id=current_user.id,
            occurred_at=now,
            resource_spec_id=exchange.resource_spec_id,
            quantity=exchange.quantity,
            unit=exchange.unit,
            to_agent_id=other_id,
            from_agent_id=exchange.provider_id,
            exchange_id=exchange.id,
            created_at=now,
            author=current_user.id,
        )
        event_repo.create(event)

        # Mark this party as completed
        if is_provider:
            exchange.provider_completed = True
            exchange.provider_event_id = event.id
        else:
            exchange.receiver_completed = True
            exchange.receiver_event_id = event.id

        # Update status if both completed
        if exchange.is_completed():
            exchange.status = ExchangeStatus.COMPLETED

        updated_exchange = exchange_repo.update(exchange)

        enriched = await _enrich_exchange(db, updated_exchange)

        publisher = VFBundlePublisher()
        publisher.publish_vf_object(updated_exchange, "Exchange")

        db.close()

        return {
            "status": "updated",
            "exchange": enriched,
            "event": event.to_dict(),
            "fully_completed": updated_exchange.is_completed()
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
