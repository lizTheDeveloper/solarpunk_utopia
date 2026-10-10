"""
Temporal Justice Service

Business logic for temporal justice features.
"""

from datetime import datetime, timedelta, UTC, date, time
from typing import List, Optional, Dict, Any

from app.database.temporal_justice_repository import TemporalJusticeRepository
from app.models.temporal_justice import (
    AvailabilityWindow,
    SlowExchange,
    TimeContribution,
    ChunkOffer,
    TemporalJusticeMetrics,
    TemporalAvailabilityPreference,
    SlowExchangeStatus,
    ContributionType,
    RecurrenceType,
)


class TemporalJusticeService:
    """Service for temporal justice operations"""

    def __init__(self, repository: TemporalJusticeRepository):
        self.repo = repository

    # Availability Management

    async def add_availability_window(
        self,
        user_id: str,
        duration_minutes: int,
        recurrence_type: str,
        day_of_week: Optional[int] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        specific_date: Optional[str] = None,
        specific_start_time: Optional[str] = None,
        description: Optional[str] = None,
    ) -> AvailabilityWindow:
        """Add an availability window for a user"""
        return await self.repo.create_availability_window(
            user_id=user_id,
            duration_minutes=duration_minutes,
            recurrence_type=RecurrenceType(recurrence_type),
            day_of_week=day_of_week,
            start_time=start_time,
            end_time=end_time,
            specific_date=specific_date,
            specific_start_time=specific_start_time,
            description=description,
        )

    async def get_user_availability(
        self, user_id: str, active_only: bool = True
    ) -> List[AvailabilityWindow]:
        """Get user's availability windows"""
        return await self.repo.get_user_availability_windows(user_id, active_only)

    # Slow Exchange Management

    async def create_slow_exchange(
        self,
        offerer_id: str,
        requester_id: str,
        what: str,
        category: str,
        expected_duration_days: int,
        proposal_id: Optional[str] = None,
        deadline_days: Optional[int] = None,
    ) -> SlowExchange:
        """Create a new slow exchange"""
        deadline = None
        if deadline_days:
            deadline = datetime.now(UTC) + timedelta(days=deadline_days)

        return await self.repo.create_slow_exchange(
            offerer_id=offerer_id,
            requester_id=requester_id,
            what=what,
            category=category,
            expected_duration_days=expected_duration_days,
            proposal_id=proposal_id,
            deadline=deadline,
        )

    async def update_slow_exchange(
        self,
        exchange_id: str,
        status: str,
        note: Optional[str] = None,
    ) -> None:
        """Update slow exchange status"""
        await self.repo.update_slow_exchange_status(
            exchange_id=exchange_id,
            status=SlowExchangeStatus(status),
            note=note,
        )

    async def get_user_slow_exchanges(
        self, user_id: str, status: Optional[str] = None
    ) -> List[SlowExchange]:
        """Get user's slow exchanges"""
        status_enum = SlowExchangeStatus(status) if status else None
        return await self.repo.get_user_slow_exchanges(user_id, status_enum)

    async def get_slow_exchange(
        self, exchange_id: str
    ) -> Optional[SlowExchange]:
        """Get a single slow exchange by id (None if it does not exist)"""
        return await self.repo.get_slow_exchange_by_id(exchange_id)

    async def get_slow_exchanges_needing_check_in(
        self, days_since_contact: int = 7, user_id: Optional[str] = None
    ) -> List[SlowExchange]:
        """Get active slow exchanges that haven't had contact recently.

        Exchanges whose last contact is older than `days_since_contact` days,
        or that were never contacted, need a check-in. Scoped to a single
        user when `user_id` is given.
        """
        return await self.repo.get_slow_exchanges_needing_check_in(
            days_since_contact=days_since_contact, user_id=user_id
        )

    # Time Contribution Management

    async def record_contribution(
        self,
        user_id: str,
        contribution_type: str,
        description: str,
        hours_contributed: float,
        category: Optional[str] = None,
        related_exchange_id: Optional[str] = None,
        related_cell_id: Optional[str] = None,
    ) -> TimeContribution:
        """Record a time contribution"""
        return await self.repo.record_time_contribution(
            user_id=user_id,
            contribution_type=ContributionType(contribution_type),
            description=description,
            hours_contributed=hours_contributed,
            category=category,
            related_exchange_id=related_exchange_id,
            related_cell_id=related_cell_id,
        )

    async def acknowledge_contribution(
        self, contribution_id: str, acknowledging_user_id: str
    ) -> None:
        """Acknowledge someone's time contribution"""
        await self.repo.acknowledge_contribution(contribution_id, acknowledging_user_id)

    # Chunk Offer Management

    async def create_chunk_offer(
        self,
        proposal_id: str,
        user_id: str,
        availability_window_id: str,
        what_offered: str,
        category: str,
    ) -> ChunkOffer:
        """Create a chunk offer"""
        return await self.repo.create_chunk_offer(
            proposal_id=proposal_id,
            user_id=user_id,
            availability_window_id=availability_window_id,
            what_offered=what_offered,
            category=category,
        )

    async def claim_chunk_offer(
        self, chunk_id: str, claiming_user_id: str
    ) -> ChunkOffer:
        """Claim a chunk offer"""
        return await self.repo.claim_chunk_offer(chunk_id, claiming_user_id)

    async def get_available_chunk_offers(
        self, category: Optional[str] = None
    ) -> List[ChunkOffer]:
        """Get available chunk offers"""
        return await self.repo.get_available_chunk_offers(category)

    async def match_chunk_offers_with_needs(
        self, category: str, day_of_week: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Match chunk offers with needs based on category and timing.

        This is where the matchmaker would integrate temporal justice.
        For now, just return available chunks.
        """
        chunks = await self.repo.get_available_chunk_offers(category)

        # Would need to cross-reference with needs/requests
        # and check availability window compatibility
        return [
            {
                "chunk_id": chunk.id,
                "what_offered": chunk.what_offered,
                "category": chunk.category,
                "availability_window_id": chunk.availability_window_id,
            }
            for chunk in chunks
        ]

    # Metrics

    async def get_temporal_justice_metrics(
        self, days_back: int = 30
    ) -> TemporalJusticeMetrics:
        """Get temporal justice metrics"""
        period_end = datetime.now(UTC)
        period_start = period_end - timedelta(days=days_back)

        return await self.repo.calculate_temporal_justice_metrics(
            period_start, period_end
        )

    # Async Voting

    async def record_vote(
        self,
        proposal_id: str,
        user_id: str,
        vote: str,
        voting_notes: Optional[str] = None,
        proposal_created_at: Optional[datetime] = None,
    ):
        """Record an async vote"""
        return await self.repo.record_async_vote(
            proposal_id=proposal_id,
            user_id=user_id,
            vote=vote,
            voting_notes=voting_notes,
            proposal_created_at=proposal_created_at,
        )

    # Helper Methods

    async def suggest_slow_exchange(
        self, user_id: str, what: str, category: str
    ) -> bool:
        """
        Check if a slow exchange mode would be better for this user.

        Returns True if user has fragmented availability or care responsibilities.
        """
        windows = await self.repo.get_user_availability_windows(user_id)

        # If user has defined availability windows, they likely have fragmented time
        if len(windows) > 0:
            return True

        # Could also check user preferences
        # (would need to query users table for temporal_availability_preference)

        return False

    async def get_coordination_suggestions(
        self, exchange_id: str, weeks_ahead: int = 4
    ) -> List[Dict[str, Any]]:
        """
        Get suggestions for coordinating a slow exchange based on
        both parties' availability windows.

        Returns concrete start/end datetimes where both parties' windows
        overlap, for the next `weeks_ahead` weeks. Empty when the exchange
        does not exist or the parties' windows never overlap.
        """
        exchange = await self.repo.get_slow_exchange_by_id(exchange_id)
        if exchange is None:
            return []

        offerer_windows = await self.repo.get_user_availability_windows(
            exchange.offerer_id
        )
        requester_windows = await self.repo.get_user_availability_windows(
            exchange.requester_id
        )

        # Window times are stored as wall-clock HH:MM strings with no
        # timezone, so compare against the UTC wall clock.
        now = datetime.now(UTC).replace(tzinfo=None)

        suggestions: List[Dict[str, Any]] = []
        seen = set()
        for offerer_window in offerer_windows:
            for requester_window in requester_windows:
                shared = self._shared_window_occurrences(
                    offerer_window, requester_window, now, weeks_ahead
                )
                for start, end in shared:
                    key = (start, end)
                    if key in seen:
                        continue
                    seen.add(key)
                    suggestions.append(
                        {
                            "start": start.isoformat(),
                            "end": end.isoformat(),
                            "day_of_week": start.weekday(),
                            "offerer_window_id": offerer_window.id,
                            "requester_window_id": requester_window.id,
                        }
                    )

        return suggestions

    @staticmethod
    def _parse_hhmm(value: Optional[str]) -> Optional[time]:
        if not value:
            return None
        try:
            hours, minutes = value.split(":")
            return time(int(hours), int(minutes))
        except (ValueError, TypeError):
            return None

    def _window_occurrences(
        self, window: AvailabilityWindow, now: datetime, weeks_ahead: int
    ) -> List[tuple]:
        """Concrete (start, end) datetimes a window covers in the next
        `weeks_ahead` weeks. Windows without a fixed time (flexible) yield
        no occurrences - there is no honest way to pin them to a moment."""
        occurrences: List[tuple] = []

        if window.recurrence_type == RecurrenceType.WEEKLY and window.day_of_week is not None:
            start_time = self._parse_hhmm(window.start_time)
            end_time = self._parse_hhmm(window.end_time)
            if end_time is None:
                if start_time is None:
                    return occurrences
                end_time = (
                    datetime.combine(now.date(), start_time)
                    + timedelta(minutes=window.duration_minutes)
                ).time()
            if start_time is None or end_time <= start_time:
                return occurrences

            last_day = (now + timedelta(weeks=weeks_ahead)).date()
            day = now.date()
            while day <= last_day and len(occurrences) < weeks_ahead:
                if day.weekday() == window.day_of_week:
                    start = datetime.combine(day, start_time)
                    end = datetime.combine(day, end_time)
                    if start >= now:
                        occurrences.append((start, end))
                day += timedelta(days=1)
        elif (
            window.recurrence_type == RecurrenceType.ONE_TIME
            and window.specific_date
            and window.specific_start_time
        ):
            start_time = self._parse_hhmm(window.specific_start_time)
            if start_time is not None:
                try:
                    start = datetime.combine(
                        date.fromisoformat(window.specific_date), start_time
                    )
                except ValueError:
                    start = None
                if start is not None and start >= now:
                    end = start + timedelta(minutes=window.duration_minutes)
                    occurrences.append((start, end))

        return occurrences

    def _shared_window_occurrences(
        self,
        window_a: AvailabilityWindow,
        window_b: AvailabilityWindow,
        now: datetime,
        weeks_ahead: int,
    ) -> List[tuple]:
        """(start, end) datetimes both windows are free for simultaneously."""
        shared: List[tuple] = []
        for start_a, end_a in self._window_occurrences(window_a, now, weeks_ahead):
            for start_b, end_b in self._window_occurrences(window_b, now, weeks_ahead):
                if start_a.date() != start_b.date():
                    continue
                start = max(start_a, start_b)
                end = min(end_a, end_b)
                if start < end:
                    shared.append((start, end))
        return shared
