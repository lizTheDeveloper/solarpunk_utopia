"""
Governance service - Business logic for silence weight voting.

bell hooks: "I will not have my life narrowed down. I will not bow down to
somebody else's whim or to someone else's ignorance."

Respecting silence IS respecting voice.
"""

import os
import uuid
from typing import Dict, List, Optional
from datetime import datetime, timedelta

from app.database.governance_repository import GovernanceRepository
from app.database.db import DB_PATH
from app.models.governance import (
    VoteSession,
    VoteOutreach,
    VoteChoice,
    SilenceMetrics
)
from app.services.notification_service import (
    NotificationDelivery,
    build_notification_service
)


class GovernanceService:
    """Service for managing governance votes with silence awareness"""

    def __init__(self, repo: GovernanceRepository, notifications=None):
        self.repo = repo
        # Notification transport for vote check-ins (GAP-170). None means
        # no transport is configured; delivery is then reported honestly
        # as 'unavailable' — never claimed as sent.
        self.notifications = notifications

    async def create_vote(
        self,
        proposal_id: str,
        cell_id: str,
        duration_hours: int = 72,
        quorum_required: Optional[float] = None
    ) -> VoteSession:
        """
        Create a new vote session.

        Args:
            proposal_id: ID of the proposal being voted on
            cell_id: ID of the cell voting
            duration_hours: How long the vote stays open (default: 3 days)
            quorum_required: Minimum participation rate (0.0-1.0) for critical votes

        Returns:
            Created vote session
        """
        # Eligible voters are the cell's active members, read from the
        # same database the cells API writes memberships to.
        eligible_voters = await self._get_cell_members(cell_id)

        session = VoteSession(
            id=str(uuid.uuid4()),
            proposal_id=proposal_id,
            cell_id=cell_id,
            opened_at=datetime.now(),
            closes_at=datetime.now() + timedelta(hours=duration_hours),
            eligible_voters=eligible_voters,
            votes={},
            extended_count=0,
            quorum_required=quorum_required
        )

        return await self.repo.create_vote_session(session)

    async def cast_vote(
        self,
        session_id: str,
        user_id: str,
        choice: VoteChoice
    ) -> VoteSession:
        """
        Cast a vote.

        Args:
            session_id: ID of the vote session
            user_id: ID of the user voting
            choice: yes/no/abstain

        Returns:
            Updated vote session

        Raises:
            ValueError: If session not found, closed, or user not eligible
        """
        return await self.repo.cast_vote(session_id, user_id, choice)

    async def check_silence_weight(self, session_id: str) -> SilenceMetrics:
        """
        Get silence and participation metrics for display.

        These are computed on-the-fly, not stored.

        Returns:
            Silence metrics with gentle prompt if needed
        """
        session = await self.repo.get_vote_session(session_id)
        if not session:
            raise ValueError("Session not found")

        metrics = SilenceMetrics(
            silence_weight=session.silence_weight,
            participation_rate=session.participation_rate,
            should_pause=session.should_pause,
            has_quorum=session.has_quorum,
            silent_count=len(session.silent_voters),
            voted_count=len(session.votes),
            eligible_count=len(session.eligible_voters)
        )

        # Add gentle prompt if silence is high
        if session.silence_weight > 0.5:
            metrics.prompt = (
                f"{metrics.silent_count} people haven't voted yet. "
                "More people are silent than voted. What does this mean?"
            )
        elif session.silence_weight > 0.3:
            metrics.prompt = (
                f"{metrics.silent_count} people haven't voted yet. "
                "Consider reaching out gently."
            )

        return metrics

    async def send_gentle_check_in(
        self,
        session_id: str,
        moderator_id: str
    ) -> VoteOutreach:
        """
        Send a gentle check-in to silent voters.

        bell hooks: No shaming, no pressure. Just awareness.

        Args:
            session_id: ID of the vote session
            moderator_id: ID of the moderator sending the check-in

        Returns:
            Ephemeral outreach record (will be auto-purged)

        Note:
            - Message is gentle, not demanding
            - No tracking of who responds or why
            - Record is ephemeral (deleted when vote closes)
        """
        session = await self.repo.get_vote_session(session_id)
        if not session:
            raise ValueError("Session not found")

        if not session.silent_voters:
            raise ValueError("No silent voters to notify")

        # Create non-shaming message
        message = (
            f"We're voting on a proposal. No pressure to vote, but wanted you to know. "
            f"Closes {session.closes_at.strftime('%b %d at %I:%M%p')}. "
            f"Your voice matters, and so does your silence."
        )

        outreach = VoteOutreach(
            id=str(uuid.uuid4()),
            vote_session_id=session_id,
            sent_at=datetime.now(),
            sent_to=session.silent_voters,
            sent_by=moderator_id,
            message=message,
            purge_at=session.closes_at  # Auto-purge when vote closes
        )

        # Save ephemeral record
        await self.repo.create_outreach(outreach)

        # Deliver the check-in to every silent voter. If a notification
        # transport is wired in, one DTN bundle goes out per silent voter
        # and the real per-recipient state is attached. If no transport is
        # configured, delivery is reported as 'unavailable' — we never
        # claim a check-in was sent when nothing was delivered.
        if self.notifications is not None:
            delivery = await self.notifications.send_batch(
                user_ids=outreach.sent_to,
                message=outreach.message,
                type="gentle_reminder"
            )
        else:
            delivery = NotificationDelivery(
                status="unavailable",
                delivered_to=[],
                bundle_ids={},
                reason="no notification transport configured"
            )

        # Attach honest delivery state (ephemeral, not persisted).
        outreach.delivery = delivery.model_dump() if hasattr(delivery, "model_dump") else dict(delivery)

        return outreach

    async def extend_vote_session(
        self,
        session_id: str,
        additional_hours: int,
        extended_by: Optional[str] = None
    ) -> VoteSession:
        """
        Extend voting period (useful for low participation).

        Args:
            session_id: ID of the vote session
            additional_hours: Hours to extend
            extended_by: Real user id of the authenticated caller
                (GAP-179: actions are recorded under the person who
                performed them, never a stub id).

        Returns:
            Updated vote session
        """
        session = await self.repo.get_vote_session(session_id)
        if not session:
            raise ValueError("Session not found")

        new_closes_at = session.closes_at + timedelta(hours=additional_hours)
        return await self.repo.extend_vote_session(
            session_id, new_closes_at, extended_by=extended_by
        )

    async def get_active_sessions(self, cell_id: str) -> List[VoteSession]:
        """Get all active vote sessions for a cell"""
        return await self.repo.get_active_sessions(cell_id)

    async def get_session(self, session_id: str) -> Optional[VoteSession]:
        """Get a specific vote session"""
        return await self.repo.get_vote_session(session_id)

    async def purge_expired_outreach(self, as_of: Optional[datetime] = None) -> int:
        """
        Delete expired outreach records (privacy protection).

        This should be called periodically by a background job.

        Args:
            as_of: Optional datetime to use for comparison (for testing).
                   Defaults to current time.

        Returns:
            Number of records deleted
        """
        return await self.repo.purge_expired_outreach(as_of=as_of)

    # Helper methods

    async def _get_cell_members(self, cell_id: str) -> List[str]:
        """
        Get list of user IDs who are members of the cell.
        """
        # Query actual cell memberships from database
        members = await self.repo.get_cell_member_ids(cell_id)
        return members

    def _generate_id(self) -> str:
        """Generate a unique ID"""
        return str(uuid.uuid4())


# Dependency injection helper
def build_governance_service(db_path: Optional[str] = None) -> GovernanceService:
    """Build a governance service on the app database (DB_PATH env var, else
    the app's standard data file) — the one the cells API writes
    cell_memberships into, so eligible voters are real cell members.

    The check-in notification transport is wired to real DTN bundle
    delivery (BundleService). If the transport cannot be constructed, the
    service still works and reports check-in delivery as 'unavailable'.
    """
    if db_path is None:
        db_path = os.environ.get("DB_PATH") or str(DB_PATH)
    return GovernanceService(
        GovernanceRepository(db_path),
        notifications=build_notification_service()
    )


def get_governance_service() -> GovernanceService:
    """FastAPI dependency. Takes no parameters on purpose: any parameter here
    would become a client-controlled query parameter (e.g. ?db_path=)."""
    return build_governance_service()
