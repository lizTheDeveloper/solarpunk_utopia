"""
Notification delivery over the DTN mesh.

Notifications (e.g. gentle vote check-ins) go out as signed DTN bundles
via BundleService: one bundle per recipient, addressed by the
``user:<id>`` tag (DTN addressing) with audience PRIVATE so the bundle
is only delivered directly to that user's node.

Honesty rule (GAP-170): if a bundle cannot be enqueued for a recipient,
that is reported — delivery is never claimed. "queued" means the signed
bundle is in this node's outbox awaiting a mesh peer (store-and-forward);
it is not a claim that the recipient's device has been reached.
"""

import logging
from typing import Dict, List, Optional

from pydantic import BaseModel

from app.models.bundle import BundleCreate
from app.models.priority import Audience, Priority, Topic

from .bundle_service import BundleService
from .crypto_service import CryptoService

logger = logging.getLogger(__name__)


class NotificationDelivery(BaseModel):
    """
    Honest delivery state for a batch of notifications.

    status:
      - "queued": one signed DTN bundle was enqueued in the outbox for
        every recipient.
      - "partial": some recipients got a bundle, others failed.
      - "unavailable": no bundle could be enqueued (transport missing or
        every creation failed).
    """
    status: str
    delivered_to: List[str] = []
    bundle_ids: Dict[str, str] = {}
    reason: Optional[str] = None


class NotificationService:
    """Sends notifications to users as DTN bundles via BundleService."""

    def __init__(self, bundle_service: BundleService):
        self.bundle_service = bundle_service

    async def send_batch(
        self,
        user_ids: List[str],
        message: str,
        type: str = "gentle_reminder",
    ) -> NotificationDelivery:
        """
        Send one notification to each user in user_ids.

        Args:
            user_ids: Recipient user IDs.
            message: Human-readable notification text.
            type: Notification type tag (e.g. "gentle_reminder").

        Returns:
            NotificationDelivery with the real per-recipient state.
        """
        if not user_ids:
            return NotificationDelivery(
                status="unavailable", reason="no recipients"
            )

        delivered_to: List[str] = []
        bundle_ids: Dict[str, str] = {}
        failures: Dict[str, str] = {}

        for user_id in user_ids:
            try:
                bundle = await self.bundle_service.create_bundle(
                    BundleCreate(
                        payload={
                            "notification_type": type,
                            "recipient_id": user_id,
                            "message": message,
                        },
                        payloadType="coordination:Notification",
                        priority=Priority.NORMAL,
                        audience=Audience.PRIVATE,
                        topic=Topic.COORDINATION,
                        tags=["notification", type, f"user:{user_id}"],
                        hopLimit=10,
                        ttl_hours=72,
                    )
                )
                delivered_to.append(user_id)
                bundle_ids[user_id] = bundle.bundleId
            except Exception as e:
                # Do not link the user to the situation in logs
                logger.warning(
                    "notification bundle enqueue failed for recipient: %s", e
                )
                failures[user_id] = str(e)

        if not delivered_to:
            return NotificationDelivery(
                status="unavailable",
                reason="no notification bundles could be enqueued",
            )
        if failures:
            return NotificationDelivery(
                status="partial",
                delivered_to=delivered_to,
                bundle_ids=bundle_ids,
                reason=f"enqueue failed for {len(failures)} of {len(user_ids)} recipients",
            )
        return NotificationDelivery(
            status="queued",
            delivered_to=delivered_to,
            bundle_ids=bundle_ids,
        )


def build_notification_service() -> Optional[NotificationService]:
    """Build the real notification transport (DTN bundles via BundleService).

    Returns None when the transport genuinely cannot be constructed (node
    keypair unavailable); callers must then report delivery as
    'unavailable' rather than claim success.
    """
    try:
        crypto = CryptoService()
    except Exception as e:
        logger.warning("notification transport unavailable: %s", e)
        return None
    return NotificationService(BundleService(crypto))
