"""
Discovery API - Cross-community resource discovery

Implements the "pull, not push" model for inter-community sharing.
Individuals control their visibility. You browse what's available.
"""
import sqlite3
from fastapi import APIRouter, Depends, Query, HTTPException
from typing import Optional, List
from pydantic import BaseModel

from ...models.sharing_preference import (
    SharingPreference,
    SharingPreferenceCreate,
    SharingPreferenceUpdate,
)
from ...models.vf.listing import Listing
from ...repositories.sharing_preference_repo import SharingPreferenceRepository
from ...repositories.vf.agent_repo import AgentRepository
from ...repositories.vf.listing_repo import ListingRepository
from ...repositories.vf.location_repo import LocationRepository
from ...services.inter_community_service import InterCommunityService
from ...database import get_database
from app.database.vouch_repository import VouchRepository


router = APIRouter(prefix="/discovery", tags=["discovery"])


class DiscoveryResult(BaseModel):
    """A discovered resource with metadata."""
    listing: Listing
    distance_km: Optional[float] = None
    trust_score: Optional[float] = None
    is_cross_community: bool = False


def get_inter_community_service() -> InterCommunityService:
    """Dependency injection for InterCommunityService."""
    db = get_database()
    db.connect()
    sharing_pref_repo = SharingPreferenceRepository(db.db_path)
    vouch_repo = VouchRepository(db.db_path)
    return InterCommunityService(sharing_pref_repo, vouch_repo)


def get_listing_repo() -> ListingRepository:
    """Dependency injection for ListingRepository."""
    db = get_database()
    db.connect()
    return ListingRepository(db.conn)


# Distances are reported as coarse bands, never exact: exact distances from
# several known viewpoints would let anyone trilaterate where a person lives.
DISTANCE_BANDS_KM = (1, 2, 5, 10, 25, 50, 100, 250, 500, 1000)


def _coarse_distance_km(distance_km: float) -> float:
    """Round a distance UP to the next band boundary (beyond the last band, to the next 1000 km)."""
    for band in DISTANCE_BANDS_KM:
        if distance_km <= band:
            return float(band)
    return float(-(-distance_km // 1000) * 1000)


def _community_ids_for_user(conn: sqlite3.Connection, user_id: str) -> List[str]:
    """Community memberships for a user (empty when none or table absent)."""
    try:
        cursor = conn.execute(
            "SELECT community_id FROM community_memberships WHERE user_id = ?",
            (user_id,),
        )
        return [row[0] for row in cursor.fetchall()]
    except sqlite3.OperationalError:
        return []


def _location_coords(
    location_repo: LocationRepository, location_id: Optional[str]
) -> tuple:
    """(latitude, longitude) for a location, or (None, None) when unknown."""
    if location_id:
        location = location_repo.find_by_id(location_id)
        if location and location.latitude is not None and location.longitude is not None:
            return location.latitude, location.longitude
    return None, None


def _agent_location(
    agent_repo: AgentRepository,
    location_repo: LocationRepository,
    agent_id: Optional[str],
) -> tuple:
    """The agent's primary location coordinates, or (None, None)."""
    if not agent_id:
        return None, None
    agent = agent_repo.find_by_id(agent_id)
    if agent and agent.primary_location_id:
        return _location_coords(location_repo, agent.primary_location_id)
    return None, None


@router.get("/resources", response_model=List[DiscoveryResult])
async def discover_resources(
    user_id: str = Query(..., description="User ID for filtering visibility"),
    resource_type: Optional[str] = Query(None, description="Filter by resource type (offer/need)"),
    category: Optional[str] = Query(None, description="Filter by category"),
    max_distance_km: Optional[float] = Query(50, description="Maximum distance in kilometers"),
    min_trust: float = Query(0.3, description="Minimum trust score required"),
    service: InterCommunityService = Depends(get_inter_community_service),
):
    """
    Discover resources from people who've chosen to share widely.

    This is a PULL model - you browse what's available.
    Creators chose to make things visible. You choose what to look at.

    Only returns resources you have permission to see based on:
    1. Creator's visibility settings (per-listing override or preference)
    2. Your trust connection to creator
    3. Distance (when both locations are known)
    4. Block lists
    """
    # Open the connection in this (async) context so the sqlite connection
    # is created and used in the same thread, like the other VF endpoints.
    db = get_database()
    db.connect()
    listing_repo = ListingRepository(db.conn)
    agent_repo = AgentRepository(db.conn)
    location_repo = LocationRepository(db.conn)

    # Get all listings (offers and needs)
    all_listings = listing_repo.list_listings(
        listing_type=resource_type,
        category=category,
    )

    # Resolve the viewer's real context from the schema:
    # community_memberships for community, agents.primary_location_id for location
    conn = db.conn
    viewer_communities = _community_ids_for_user(conn, user_id)
    viewer_lat, viewer_lon = _agent_location(agent_repo, location_repo, user_id)

    # Filter to only visible resources
    visible_results: List[DiscoveryResult] = []

    for listing in all_listings:
        # Don't show your own listings in discovery; anonymous gifts have
        # no creator to attribute visibility to (community-shelf endpoints)
        if not listing.agent_id or listing.agent_id == user_id:
            continue

        # Resolve creator context: community from the listing, location
        # from the listing's location reference
        creator_community_id = listing.community_id
        same_community = (
            creator_community_id is not None
            and creator_community_id in viewer_communities
        )
        viewer_community_id = (
            creator_community_id
            if same_community
            else (viewer_communities[0] if viewer_communities else None)
        )
        is_cross_community = (
            creator_community_id is not None
            and bool(viewer_communities)
            and not same_community
        )
        creator_lat, creator_lon = _location_coords(location_repo, listing.location_id)

        # Check if viewer can see this resource
        can_see = await service.can_see_resource(
            viewer_id=user_id,
            creator_id=listing.agent_id,
            viewer_community_id=viewer_community_id,
            creator_community_id=creator_community_id,
            viewer_lat=viewer_lat,
            viewer_lon=viewer_lon,
            creator_lat=creator_lat,
            creator_lon=creator_lon,
            visibility_override=listing.visibility,
        )

        if not can_see:
            continue

        # Compute metadata for this result
        trust_score = service._compute_trust_between(user_id, listing.agent_id)

        distance_km = None
        if (
            viewer_lat is not None
            and viewer_lon is not None
            and creator_lat is not None
            and creator_lon is not None
        ):
            distance_km = service._calculate_distance_km(
                viewer_lat, viewer_lon, creator_lat, creator_lon
            )
            # Filter on the exact distance; only ever report the coarse band.
            if max_distance_km is not None and distance_km > max_distance_km:
                continue
            distance_km = _coarse_distance_km(distance_km)

        visible_results.append(
            DiscoveryResult(
                listing=listing,
                distance_km=distance_km,
                trust_score=trust_score,
                is_cross_community=is_cross_community,
            )
        )

    # Apply trust filter
    visible_results = [
        result for result in visible_results
        if (result.trust_score or 0) >= min_trust
    ]

    # (max_distance_km was applied above on exact distances. Listings without
    # known location data can't be measured, so they are kept rather than
    # silently dropped or given a fake distance.)
    return visible_results


@router.get("/preferences/{user_id}", response_model=SharingPreference)
async def get_sharing_preference(
    user_id: str,
    service: InterCommunityService = Depends(get_inter_community_service),
):
    """Get user's sharing preference."""
    return service.get_sharing_preference(user_id)


@router.put("/preferences/{user_id}", response_model=SharingPreference)
async def update_sharing_preference(
    user_id: str,
    update: SharingPreferenceUpdate,
    service: InterCommunityService = Depends(get_inter_community_service),
):
    """Update user's sharing preference."""
    # Get current preference
    current_pref = service.get_sharing_preference(user_id)

    # Apply updates
    if update.visibility is not None:
        current_pref.visibility = update.visibility
    if update.location_precision is not None:
        current_pref.location_precision = update.location_precision
    if update.local_radius_km is not None:
        current_pref.local_radius_km = update.local_radius_km

    # Save - convert to Create model
    update_data = SharingPreferenceCreate(
        visibility=current_pref.visibility,
        location_precision=current_pref.location_precision,
        local_radius_km=current_pref.local_radius_km
    )
    return service.set_sharing_preference(user_id, update_data)


@router.post("/preferences/{user_id}", response_model=SharingPreference, status_code=201)
async def create_sharing_preference(
    user_id: str,
    create: SharingPreferenceCreate,
    service: InterCommunityService = Depends(get_inter_community_service),
):
    """Create sharing preference for user."""
    return service.set_sharing_preference(user_id, create)
