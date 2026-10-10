"""
ValueFlows Database Client

Provides a clean interface for agents to query the ValueFlows database.
Handles connection management and repository instantiation.

The ValueFlows node keeps its own top-level ``app`` package under
``valueflows_node/``.  The root of this repository has a different
top-level ``app`` package (the one this client lives in), and Python
can only bind one module to a top-level name at a time.  A sys.path
trick cannot rebind the root ``app`` package once it is imported (which
is always the case for agents), so this module registers the node's
``app`` tree under the distinct name ``vfnode_app`` instead.  All
relative imports inside the node keep working unchanged.
"""

import importlib.machinery
import importlib.util
import os
import sqlite3
import logging
import sys
from pathlib import Path
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

_VFNODE_PACKAGE = "vfnode_app"


def _load_vfnode_package() -> None:
    """Register valueflows_node/app in sys.modules as ``vfnode_app``.

    The node's ``app`` directory has no ``__init__.py`` (namespace
    package), so the package module is created manually with its
    ``__path__`` pointed at the node tree.  Submodules are then imported
    by the normal machinery as ``vfnode_app.<submodule>``.
    """
    if _VFNODE_PACKAGE in sys.modules:
        return
    vf_root = str(Path(__file__).resolve().parent.parent.parent / "valueflows_node" / "app")
    spec = importlib.machinery.ModuleSpec(_VFNODE_PACKAGE, loader=None, is_package=True)
    spec.submodule_search_locations = [vf_root]
    module = importlib.util.module_from_spec(spec)
    module.__path__ = [vf_root]
    sys.modules[_VFNODE_PACKAGE] = module


_load_vfnode_package()

from vfnode_app.database import get_database  # noqa: E402,F401
from vfnode_app.repositories.vf.listing_repo import ListingRepository  # noqa: E402
from vfnode_app.repositories.vf.agent_repo import AgentRepository  # noqa: E402
from vfnode_app.repositories.vf.location_repo import LocationRepository  # noqa: E402
from vfnode_app.repositories.vf.resource_spec_repo import ResourceSpecRepository  # noqa: E402
from vfnode_app.models.vf.listing import Listing, ListingType  # noqa: E402,F401
from vfnode_app.models.vf.resource_spec import ResourceCategory  # noqa: E402


class VFClient:
    """
    Client for querying ValueFlows database from agents.

    Provides high-level query methods that return dictionaries
    suitable for agent analysis.
    """

    def __init__(self, db_path: Optional[str] = None):
        """
        Initialize VF client.

        Args:
            db_path: Optional path to ValueFlows database.  When omitted,
                the DATABASE_PATH environment variable is used (the
                convention the rest of the app uses for the VF database,
                e.g. trust_middleware, vouch, attestation), falling back
                to valueflows_node/app/database/valueflows.db.
        """
        if db_path is None:
            db_path = os.environ.get("DATABASE_PATH") or str(
                Path(__file__).parent.parent.parent / "valueflows_node" / "app" / "database" / "valueflows.db"
            )

        self.db_path = db_path
        self.conn: Optional[sqlite3.Connection] = None

    def connect(self):
        """Open database connection"""
        if self.conn is None:
            self.conn = sqlite3.connect(self.db_path)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys = ON")
        return self.conn

    def close(self):
        """Close database connection"""
        if self.conn:
            self.conn.close()
            self.conn = None

    def __enter__(self):
        """Context manager entry"""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit"""
        self.close()

    async def get_active_offers(
        self,
        category: Optional[str] = None,
        location_id: Optional[str] = None,
        limit: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Get active offer listings.

        Args:
            category: Filter by category (e.g., "food:produce")
            location_id: Filter by location
            limit: Maximum results

        Returns:
            List of offer dictionaries with denormalized data for analysis
        """
        self.connect()
        listing_repo = ListingRepository(self.conn)

        # Parse category if provided
        category_enum = None
        if category:
            # Map string categories to enum (simplified mapping)
            category_map = {
                "food:produce": ResourceCategory.FOOD,
                "seeds:vegetables": ResourceCategory.SEEDS,
                "tools": ResourceCategory.TOOLS,
                "services": ResourceCategory.SERVICES,
            }
            category_enum = category_map.get(category)

        # Query listings
        listings = listing_repo.find_offers(
            category=category_enum,
            location_id=location_id,
            status="active",
            limit=limit
        )

        # Convert to dictionaries with denormalized data
        results = []
        for listing in listings:
            # Get related objects
            agent = self._get_agent(listing.agent_id)
            location = self._get_location(listing.location_id) if listing.location_id else None
            resource_spec = self._get_resource_spec(listing.resource_spec_id)

            results.append({
                "id": listing.id,
                "user_id": listing.agent_id,
                "user_name": agent.get("name") if agent else "Unknown",
                "resource": resource_spec.get("name") if resource_spec else "Unknown",
                "category": category or "general",
                "quantity": listing.quantity,
                "unit": listing.unit,
                "location": location.get("name") if location else "Unknown",
                "location_coords": (location.get("latitude"), location.get("longitude")) if location else None,
                "available_from": listing.available_from,
                "available_until": listing.available_until,
                "title": listing.title,
                "description": listing.description,
                "preferences": [listing.description] if listing.description else [],
                "bundle_id": f"bundle:offer-{listing.id}",
                "listing_obj": listing,  # Include original object
            })

        return results

    async def get_active_needs(
        self,
        category: Optional[str] = None,
        location_id: Optional[str] = None,
        limit: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Get active need listings.

        Args:
            category: Filter by category
            location_id: Filter by location
            limit: Maximum results

        Returns:
            List of need dictionaries with denormalized data for analysis
        """
        self.connect()
        listing_repo = ListingRepository(self.conn)

        # Parse category if provided
        category_enum = None
        if category:
            category_map = {
                "food:produce": ResourceCategory.FOOD,
                "seeds:vegetables": ResourceCategory.SEEDS,
                "tools": ResourceCategory.TOOLS,
                "services": ResourceCategory.SERVICES,
            }
            category_enum = category_map.get(category)

        # Query listings
        listings = listing_repo.find_needs(
            category=category_enum,
            location_id=location_id,
            status="active",
            limit=limit
        )

        # Convert to dictionaries with denormalized data
        results = []
        for listing in listings:
            # Get related objects
            agent = self._get_agent(listing.agent_id)
            location = self._get_location(listing.location_id) if listing.location_id else None
            resource_spec = self._get_resource_spec(listing.resource_spec_id)

            results.append({
                "id": listing.id,
                "user_id": listing.agent_id,
                "user_name": agent.get("name") if agent else "Unknown",
                "resource": resource_spec.get("name") if resource_spec else "Unknown",
                "category": category or "general",
                "quantity": listing.quantity,
                "unit": listing.unit,
                "location": location.get("name") if location else "Unknown",
                "location_coords": (location.get("latitude"), location.get("longitude")) if location else None,
                "needed_by": listing.available_until,
                "title": listing.title,
                "description": listing.description,
                "purpose": listing.description,
                "constraints": [listing.description] if listing.description else [],
                "bundle_id": f"bundle:need-{listing.id}",
                "listing_obj": listing,  # Include original object
            })

        return results

    def _get_agent(self, agent_id: str) -> Optional[Dict[str, Any]]:
        """Get agent by ID"""
        try:
            cursor = self.conn.cursor()
            row = cursor.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
            if row:
                return dict(row)
            return None
        except sqlite3.Error as e:
            logger.error(f"Database error fetching agent {agent_id}: {e}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error fetching agent {agent_id}: {e}", exc_info=True)
            raise

    def _get_location(self, location_id: str) -> Optional[Dict[str, Any]]:
        """Get location by ID"""
        try:
            cursor = self.conn.cursor()
            row = cursor.execute("SELECT * FROM locations WHERE id = ?", (location_id,)).fetchone()
            if row:
                return dict(row)
            return None
        except sqlite3.Error as e:
            logger.error(f"Database error fetching location {location_id}: {e}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error fetching location {location_id}: {e}", exc_info=True)
            raise

    def _get_resource_spec(self, resource_spec_id: str) -> Optional[Dict[str, Any]]:
        """Get resource spec by ID"""
        try:
            cursor = self.conn.cursor()
            row = cursor.execute("SELECT * FROM resource_specs WHERE id = ?", (resource_spec_id,)).fetchone()
            if row:
                return dict(row)
            return None
        except sqlite3.Error as e:
            logger.error(f"Database error fetching resource_spec {resource_spec_id}: {e}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error fetching resource_spec {resource_spec_id}: {e}", exc_info=True)
            raise

    async def get_inventory_by_location(self, location_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Get current inventory (active offers) by location.

        Args:
            location_id: Filter by location

        Returns:
            List of inventory items
        """
        return await self.get_active_offers(location_id=location_id)

    async def get_resource_specs(self) -> List[Dict[str, Any]]:
        """Get all resource specifications"""
        self.connect()
        cursor = self.conn.cursor()
        rows = cursor.execute("SELECT * FROM resource_specs").fetchall()
        return [dict(row) for row in rows]

    async def get_locations(self) -> List[Dict[str, Any]]:
        """Get all locations"""
        self.connect()
        cursor = self.conn.cursor()
        rows = cursor.execute("SELECT * FROM locations").fetchall()
        return [dict(row) for row in rows]

    async def get_all_listings(self, status: str = "active") -> List[Dict[str, Any]]:
        """Get all listings (offers and needs)"""
        all_listings = []
        all_listings.extend(await self.get_active_offers())
        all_listings.extend(await self.get_active_needs())
        return all_listings

    async def get_work_sessions(self) -> List[Dict[str, Any]]:
        """Get work party sessions (Plans with type=work_party)"""
        self.connect()
        cursor = self.conn.cursor()
        rows = cursor.execute(
            "SELECT * FROM plans WHERE planned_start IS NOT NULL ORDER BY planned_start"
        ).fetchall()
        return [dict(row) for row in rows]

    async def get_lessons(self, topic: Optional[str] = None) -> List[Dict[str, Any]]:
        """Get educational lessons"""
        self.connect()
        cursor = self.conn.cursor()
        if topic:
            rows = cursor.execute(
                "SELECT * FROM lessons WHERE topic LIKE ?", (f"%{topic}%",)
            ).fetchall()
        else:
            rows = cursor.execute("SELECT * FROM lessons").fetchall()
        return [dict(row) for row in rows]

    async def get_protocols(self) -> List[Dict[str, Any]]:
        """Get protocols (repeatable processes)"""
        self.connect()
        cursor = self.conn.cursor()
        rows = cursor.execute("SELECT * FROM protocols").fetchall()
        return [dict(row) for row in rows]

    async def get_expiring_offers(self, hours: int = 168) -> List[Dict[str, Any]]:
        """
        Get offers expiring within specified hours.

        Args:
            hours: Time window (default: 168 hours = 1 week)

        Returns:
            List of expiring offer dictionaries
        """
        self.connect()
        listing_repo = ListingRepository(self.conn)

        # Query expiring listings
        listings = listing_repo.find_expiring_soon(hours=hours)

        # Filter for offers only
        offers = [l for l in listings if l.listing_type == ListingType.OFFER]

        # Convert to dictionaries with denormalized data
        results = []
        for listing in offers:
            agent = self._get_agent(listing.agent_id)
            location = self._get_location(listing.location_id) if listing.location_id else None
            resource_spec = self._get_resource_spec(listing.resource_spec_id)

            # Calculate hours until expiry (naive timestamps use local
            # time, matching find_expiring_soon's convention)
            if listing.available_until:
                if listing.available_until.tzinfo is None:
                    now = datetime.now()
                else:
                    now = datetime.now(timezone.utc)
                hours_left = (listing.available_until - now).total_seconds() / 3600
            else:
                hours_left = 99999  # No expiry

            results.append({
                "id": listing.id,
                "resource": resource_spec.get("name") if resource_spec else "Unknown",
                "category": "food",  # Simplified
                "quantity": listing.quantity,
                "unit": listing.unit,
                "expiry_date": listing.available_until,
                "hours_until_expiry": hours_left,
                "location": location.get("name") if location else "Unknown",
                "owner": agent.get("name") if agent else "Unknown",
                "title": listing.title,
                "description": listing.description,
                "bundle_id": f"bundle:offer-{listing.id}",
                "listing_obj": listing,
            })

        return results

    async def get_consume_events(
        self,
        resource_spec_id: Optional[str] = None,
        resource_name: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Get consume events (historical resource usage) for a resource.

        Matches by resource_spec_id when provided, otherwise by resource
        spec name (case-insensitive).

        Args:
            resource_spec_id: Filter by resource spec id
            resource_name: Filter by resource spec name (when no id given)
            limit: Maximum results

        Returns:
            List of event dictionaries (quantity, unit, occurred_at as
            datetime, resource_spec_id, resource_name, agent_id, location_id)
            ordered by occurred_at.  Empty list when nothing matches — the
            absence of consume events is a real, honest answer.
        """
        self.connect()

        if not resource_spec_id and not resource_name:
            return []

        if resource_spec_id:
            query = """
                SELECT e.*, rs.name AS resource_name
                FROM events e
                LEFT JOIN resource_specs rs ON e.resource_spec_id = rs.id
                WHERE e.action = 'consume' AND e.resource_spec_id = ?
                ORDER BY e.occurred_at
            """
            params: List[Any] = [resource_spec_id]
        else:
            query = """
                SELECT e.*, rs.name AS resource_name
                FROM events e
                JOIN resource_specs rs ON e.resource_spec_id = rs.id
                WHERE e.action = 'consume' AND LOWER(rs.name) = LOWER(?)
                ORDER BY e.occurred_at
            """
            params = [resource_name]

        if limit:
            query += " LIMIT ?"
            params.append(int(limit))

        cursor = self.conn.cursor()
        rows = cursor.execute(query, tuple(params)).fetchall()

        results = []
        for row in rows:
            row_dict = dict(row)
            occurred_at = None
            if row_dict.get("occurred_at"):
                try:
                    occurred_at = datetime.fromisoformat(row_dict["occurred_at"])
                except ValueError:
                    logger.warning(
                        f"Event {row_dict.get('id')} has unparseable "
                        f"occurred_at: {row_dict.get('occurred_at')!r}"
                    )
            results.append({
                "id": row_dict["id"],
                "action": row_dict["action"],
                "resource_spec_id": row_dict["resource_spec_id"],
                "resource_name": row_dict.get("resource_name"),
                "quantity": row_dict.get("quantity"),
                "unit": row_dict.get("unit"),
                "agent_id": row_dict.get("agent_id"),
                "location_id": row_dict.get("location_id"),
                "occurred_at": occurred_at,
            })

        return results

    async def get_commitments(
        self,
        agent_id: Optional[str] = None,
        status: Optional[str] = None,
        plan_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Get commitments (promises to do work or deliver resources).

        Args:
            agent_id: Filter by agent who made commitment
            status: Filter by status (proposed, accepted, in_progress, fulfilled, cancelled)
            plan_id: Filter by plan

        Returns:
            List of commitment dictionaries
        """
        self.connect()

        # Build query
        query = "SELECT * FROM commitments WHERE 1=1"
        params = []

        if agent_id:
            query += " AND agent_id = ?"
            params.append(agent_id)

        if status:
            query += " AND status = ?"
            params.append(status)

        if plan_id:
            query += " AND plan_id = ?"
            params.append(plan_id)

        query += " ORDER BY due_date"

        cursor = self.conn.cursor()
        rows = cursor.execute(query, tuple(params)).fetchall()

        # Convert to dictionaries with denormalized data
        results = []
        for row in rows:
            row_dict = dict(row)
            agent = self._get_agent(row_dict["agent_id"])
            resource_spec = self._get_resource_spec(row_dict["resource_spec_id"]) if row_dict.get("resource_spec_id") else None

            results.append({
                "id": row_dict["id"],
                "agent_id": row_dict["agent_id"],
                "agent_name": agent.get("name") if agent else "Unknown",
                "action": row_dict["action"],
                "resource": resource_spec.get("name") if resource_spec else None,
                "quantity": row_dict.get("quantity"),
                "unit": row_dict.get("unit"),
                "due_date": row_dict.get("due_date"),
                "status": row_dict.get("status"),
                "plan_id": row_dict.get("plan_id"),
                "exchange_id": row_dict.get("exchange_id"),
                "note": row_dict.get("note"),
                "created_at": row_dict.get("created_at"),
            })

        return results

    async def get_matches(
        self,
        status: Optional[str] = None,
        limit: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Get matches between offers and needs.

        Args:
            status: Filter by status (suggested, accepted, rejected, expired)
            limit: Maximum results

        Returns:
            List of match dictionaries with denormalized data
        """
        self.connect()

        query = """
            SELECT m.*, lo.title AS offer_title, ln.title AS need_title
            FROM matches m
            LEFT JOIN listings lo ON m.offer_id = lo.id
            LEFT JOIN listings ln ON m.need_id = ln.id
            WHERE 1=1
        """
        params: List[Any] = []

        if status:
            query += " AND m.status = ?"
            params.append(status)

        query += " ORDER BY m.created_at DESC"

        if limit:
            query += " LIMIT ?"
            params.append(int(limit))

        cursor = self.conn.cursor()
        rows = cursor.execute(query, tuple(params)).fetchall()

        results = []
        for row in rows:
            row_dict = dict(row)
            provider = self._get_agent(row_dict["provider_id"])
            receiver = self._get_agent(row_dict["receiver_id"])

            results.append({
                "id": row_dict["id"],
                "offer_id": row_dict["offer_id"],
                "need_id": row_dict["need_id"],
                "provider_id": row_dict["provider_id"],
                "provider_name": provider.get("name") if provider else "Unknown",
                "receiver_id": row_dict["receiver_id"],
                "receiver_name": receiver.get("name") if receiver else "Unknown",
                "status": row_dict["status"],
                "match_score": row_dict.get("match_score"),
                "match_reason": row_dict.get("match_reason"),
                "proposed_quantity": row_dict.get("proposed_quantity"),
                "proposed_unit": row_dict.get("proposed_unit"),
                "offer_title": row_dict.get("offer_title"),
                "need_title": row_dict.get("need_title"),
                "created_at": row_dict.get("created_at"),
            })

        return results

    async def get_exchanges(
        self,
        status: Optional[str] = None,
        provider_id: Optional[str] = None,
        limit: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Get exchanges (scheduled resource transfers between agents).

        Args:
            status: Filter by status (planned, in_progress, completed, cancelled)
            provider_id: Filter by providing agent
            limit: Maximum results

        Returns:
            List of exchange dictionaries with denormalized data
        """
        self.connect()

        query = """
            SELECT e.*, rs.name AS resource_name, loc.name AS location_name
            FROM exchanges e
            LEFT JOIN resource_specs rs ON e.resource_spec_id = rs.id
            LEFT JOIN locations loc ON e.location_id = loc.id
            WHERE 1=1
        """
        params: List[Any] = []

        if status:
            query += " AND e.status = ?"
            params.append(status)

        if provider_id:
            query += " AND e.provider_id = ?"
            params.append(provider_id)

        query += " ORDER BY e.created_at DESC"

        if limit:
            query += " LIMIT ?"
            params.append(int(limit))

        cursor = self.conn.cursor()
        rows = cursor.execute(query, tuple(params)).fetchall()

        results = []
        for row in rows:
            row_dict = dict(row)
            provider = self._get_agent(row_dict["provider_id"])
            receiver = self._get_agent(row_dict["receiver_id"])

            results.append({
                "id": row_dict["id"],
                "match_id": row_dict.get("match_id"),
                "provider_id": row_dict["provider_id"],
                "provider_name": provider.get("name") if provider else "Unknown",
                "receiver_id": row_dict["receiver_id"],
                "receiver_name": receiver.get("name") if receiver else "Unknown",
                "resource_spec_id": row_dict["resource_spec_id"],
                "resource": row_dict.get("resource_name"),
                "quantity": row_dict["quantity"],
                "unit": row_dict["unit"],
                "location_id": row_dict.get("location_id"),
                "location": row_dict.get("location_name"),
                "scheduled_start": row_dict.get("scheduled_start"),
                "scheduled_end": row_dict.get("scheduled_end"),
                "status": row_dict["status"],
                "created_at": row_dict.get("created_at"),
            })

        return results
