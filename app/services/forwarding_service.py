import logging
from typing import List, Optional

from ..models import Bundle, Priority, Audience, QueueName
from ..database import QueueManager

logger = logging.getLogger(__name__)


class ForwardingService:
    """
    Forwarding policy engine for DTN bundles.

    Implements:
    1. Priority-based forwarding (emergency first)
    2. Audience enforcement (public, local, trusted, private)
    3. Hop limit tracking
    4. Forwarding queue management
    """

    def __init__(self):
        """Initialize forwarding service"""
        pass

    async def get_bundles_for_forwarding(
        self,
        max_bundles: int = 100
    ) -> List[Bundle]:
        """
        Get bundles ready for forwarding, ordered by priority.

        Before reading the pending queue, locally-created bundles in the
        outbox and received bundles in the inbox are transitioned to
        pending so they are actually eligible for forwarding. Without
        this, created bundles (alerts, updates, media, API-created) would
        sit in the outbox forever and received bundles would sit in the
        inbox forever, and the sync worker (GET /sync/pull) would never
        return them.

        Priority order:
        1. emergency (never defer)
        2. perishable AND time-sensitive
        3. normal, audience=trusted/private
        4. normal, audience=public/local
        5. low

        Returns:
            List of bundles ready to forward
        """
        bundles = []

        # Transition outbox -> pending so new bundles are forwardable
        await self._drain_outbox_to_pending()

        # Transition inbox -> pending so received bundles are forwardable
        # (store-and-forward: this node custodies what it receives)
        await self._drain_inbox_to_pending()

        # Emergency bundles (highest priority)
        emergency = await QueueManager.dequeue(
            QueueName.PENDING,
            limit=max_bundles,
            priority_filter=Priority.EMERGENCY
        )
        bundles.extend(emergency)

        # Perishable bundles
        remaining = max_bundles - len(bundles)
        if remaining > 0:
            perishable = await QueueManager.dequeue(
                QueueName.PENDING,
                limit=remaining,
                priority_filter=Priority.PERISHABLE
            )
            bundles.extend(perishable)

        # Normal priority bundles
        remaining = max_bundles - len(bundles)
        if remaining > 0:
            normal = await QueueManager.dequeue(
                QueueName.PENDING,
                limit=remaining,
                priority_filter=Priority.NORMAL
            )
            bundles.extend(normal)

        # Low priority bundles
        remaining = max_bundles - len(bundles)
        if remaining > 0:
            low = await QueueManager.dequeue(
                QueueName.PENDING,
                limit=remaining,
                priority_filter=Priority.LOW
            )
            bundles.extend(low)

        return bundles[:max_bundles]

    def can_forward_to_peer(
        self,
        bundle: Bundle,
        peer_trust_score: float = 0.5,
        peer_is_local: bool = True
    ) -> tuple[bool, Optional[str]]:
        """
        Check if bundle can be forwarded to a specific peer.

        Audience enforcement:
        - PUBLIC: anyone may carry
        - LOCAL: only within community boundary (peer_is_local=True)
        - TRUSTED: only nodes meeting trust threshold (trust_score >= 0.7)
        - PRIVATE: encrypted direct delivery only (not implemented yet)

        Args:
            bundle: Bundle to forward
            peer_trust_score: Trust score of peer (0.0-1.0)
            peer_is_local: Whether peer is in local community

        Returns:
            (can_forward, reason)
        """
        # Check if bundle is expired
        if bundle.is_expired():
            return False, "Bundle expired"

        # Check if hop limit exceeded
        if bundle.is_hop_limit_exceeded():
            return False, "Hop limit exceeded"

        # Audience enforcement
        if bundle.audience == Audience.PUBLIC:
            # Anyone can carry
            return True, None

        if bundle.audience == Audience.LOCAL:
            # Only local peers
            if not peer_is_local:
                return False, "Bundle audience is LOCAL, peer not local"
            return True, None

        if bundle.audience == Audience.TRUSTED:
            # Only trusted peers (trust score >= 0.7)
            if peer_trust_score < 0.7:
                return False, f"Bundle audience is TRUSTED, peer trust score too low ({peer_trust_score})"
            return True, None

        if bundle.audience == Audience.PRIVATE:
            # Encrypted direct delivery only (not implemented yet)
            return False, "PRIVATE audience not yet implemented"

        return True, None

    async def forward_bundle(
        self,
        bundle: Bundle,
        peer_trust_score: float = 0.5,
        peer_is_local: bool = True
    ) -> tuple[bool, str]:
        """
        Forward a bundle to a peer.

        Steps:
        1. Check if forwarding is allowed
        2. Increment hop count and persist it (GAP-164): hopCount is how
           many custody transfers the bundle has undergone, so the
           persisted value is what makes the hop limit enforce itself on
           the next pull. The bundle is mutated in place, so the caller
           should serve the (now incremented) bundle object.

        Args:
            bundle: Bundle to forward
            peer_trust_score: Trust score of peer
            peer_is_local: Whether peer is local

        Returns:
            (success, message)
        """
        # Check if forwarding is allowed
        can_forward, reason = self.can_forward_to_peer(
            bundle,
            peer_trust_score,
            peer_is_local
        )

        if not can_forward:
            return False, f"Cannot forward: {reason}"

        # Increment hop count and persist it in the database
        bundle.increment_hop_count()
        persisted = await QueueManager.update_hop_count(
            bundle.bundleId, bundle.hopCount
        )
        if not persisted:
            logger.warning(
                f"Could not persist hopCount for {bundle.bundleId} (not in any queue?)"
            )

        return True, "Bundle ready for forwarding"

    async def move_to_pending(self, bundle_id: str) -> bool:
        """
        Move a bundle from outbox to pending queue.

        This is called after a bundle has been created and is ready
        for opportunistic forwarding.

        Args:
            bundle_id: Bundle to move

        Returns:
            True if successful
        """
        return await QueueManager.move(
            bundle_id,
            QueueName.OUTBOX,
            QueueName.PENDING
        )

    async def _drain_outbox_to_pending(self) -> int:
        """
        Move all bundles from the outbox queue to the pending queue.

        The outbox holds locally-created bundles; the pending queue holds
        bundles eligible for opportunistic forwarding. Nothing else in the
        system performs this transition, so without it created bundles are
        never forwarded. Idempotent: a no-op when the outbox is empty.

        Returns:
            Number of bundles moved.
        """
        moved = 0
        # Loop until the outbox is empty (new bundles can only enter the
        # outbox via create_bundle, so this terminates).
        while True:
            outbox_bundles = await QueueManager.list_queue(
                QueueName.OUTBOX, limit=500
            )
            if not outbox_bundles:
                break
            moved_this_pass = 0
            for bundle in outbox_bundles:
                if await QueueManager.move(
                    bundle.bundleId,
                    QueueName.OUTBOX,
                    QueueName.PENDING
                ):
                    moved_this_pass += 1
                else:
                    logger.error(f"Could not move bundle {bundle.bundleId} from outbox to pending")
            moved += moved_this_pass
            if moved_this_pass == 0:
                # Every remaining bundle failed to move: stop rather than spin
                # forever; they are retried on the next sync.
                break
        if moved:
            logger.info(f"Drained {moved} bundle(s) from outbox to pending")
        return moved

    async def _drain_inbox_to_pending(self) -> int:
        """
        Move all bundles from the inbox queue to the pending queue.

        The inbox holds received bundles; the pending queue holds bundles
        eligible for opportunistic forwarding. Store-and-forward means
        this node must custody-forward what it receives, so without this
        transition received bundles would never be forwarded. Idempotent:
        a no-op when the inbox is empty.

        Returns:
            Number of bundles moved.
        """
        moved = 0
        # Loop until the inbox is empty (new bundles can only enter the
        # inbox via receive_bundle, so this terminates).
        while True:
            inbox_bundles = await QueueManager.list_queue(
                QueueName.INBOX, limit=500
            )
            if not inbox_bundles:
                break
            moved_this_pass = 0
            for bundle in inbox_bundles:
                if await QueueManager.move(
                    bundle.bundleId,
                    QueueName.INBOX,
                    QueueName.PENDING
                ):
                    moved_this_pass += 1
                else:
                    logger.error(f"Could not move bundle {bundle.bundleId} from inbox to pending")
            moved += moved_this_pass
            if moved_this_pass == 0:
                # Every remaining bundle failed to move: stop rather than spin
                # forever; they are retried on the next sync.
                break
        if moved:
            logger.info(f"Drained {moved} bundle(s) from inbox to pending")
        return moved

    async def mark_delivered(self, bundle_id: str) -> bool:
        """
        Mark a bundle as delivered (move to delivered queue).

        This is called when we receive a receipt acknowledgment.

        Args:
            bundle_id: Bundle that was delivered

        Returns:
            True if successful
        """
        # Try moving from pending first
        success = await QueueManager.move(
            bundle_id,
            QueueName.PENDING,
            QueueName.DELIVERED
        )

        # If not in pending, try outbox
        if not success:
            success = await QueueManager.move(
                bundle_id,
                QueueName.OUTBOX,
                QueueName.DELIVERED
            )

        return success

    async def get_forwarding_stats(self) -> dict:
        """Get statistics about forwarding queues"""
        outbox_count = await QueueManager.count_queue(QueueName.OUTBOX)
        pending_count = await QueueManager.count_queue(QueueName.PENDING)
        delivered_count = await QueueManager.count_queue(QueueName.DELIVERED)

        # Count by priority in pending queue
        pending_bundles = await QueueManager.list_queue(QueueName.PENDING, limit=1000)

        priority_counts = {
            Priority.EMERGENCY.value: 0,
            Priority.PERISHABLE.value: 0,
            Priority.NORMAL.value: 0,
            Priority.LOW.value: 0,
        }

        for bundle in pending_bundles:
            priority_counts[bundle.priority.value] += 1

        return {
            'outbox_count': outbox_count,
            'pending_count': pending_count,
            'delivered_count': delivered_count,
            'pending_by_priority': priority_counts
        }
