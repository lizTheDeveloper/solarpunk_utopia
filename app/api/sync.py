from fastapi import APIRouter, HTTPException, Depends
from typing import List, Optional
from pydantic import BaseModel

from ..models import Bundle, Priority, QueueName
from ..models.peer import PeerRecord, PeerRegister
from ..services import BundleService, CryptoService, ForwardingService, CacheService, PeerRegistry
from ..database import QueueManager
from ..auth.middleware import require_auth
from ..auth.models import User
from ..auth.peer_auth import PeerIdentity, require_peer_auth

router = APIRouter(prefix="/sync", tags=["sync"])


class BundleIndex(BaseModel):
    """Lightweight bundle index for sync negotiation"""
    bundleId: str
    priority: Priority
    createdAt: str
    expiresAt: str
    sizeBytes: int


class SyncResponse(BaseModel):
    """Response containing bundles to sync"""
    bundles: List[Bundle]
    total_count: int


# Dependency injection
def get_crypto_service() -> CryptoService:
    return CryptoService()

def get_bundle_service(crypto: CryptoService = Depends(get_crypto_service)) -> BundleService:
    return BundleService(crypto)

def get_forwarding_service() -> ForwardingService:
    return ForwardingService()

def get_cache_service() -> CacheService:
    return CacheService()


@router.get("/index", response_model=List[BundleIndex])
async def get_bundle_index(
    queue: QueueName = QueueName.PENDING,
    limit: int = 1000
):
    """
    Get lightweight index of available bundles for sync negotiation.

    This endpoint is used by peers to discover what bundles are available
    without transferring full bundle data.

    Query parameters:
    - queue: Which queue to index (default: pending)
    - limit: Maximum number of bundles to include (default: 1000)
    """
    try:
        bundles = await QueueManager.list_queue(queue, limit=limit)

        # Convert to lightweight index
        index = []
        for bundle in bundles:
            index.append(BundleIndex(
                bundleId=bundle.bundleId,
                priority=bundle.priority,
                createdAt=bundle.createdAt.isoformat(),
                expiresAt=bundle.expiresAt.isoformat(),
                sizeBytes=len(str(bundle.payload))  # Approximate
            ))

        return index

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to get index: {str(e)}")


@router.post("/request", response_model=SyncResponse)
async def request_bundles(
    bundle_ids: List[str],
    peer: PeerIdentity = Depends(require_peer_auth),
    forwarding_service: ForwardingService = Depends(get_forwarding_service)
):
    """
    Request specific bundles by ID.

    This endpoint is called by a peer after reviewing the bundle index.
    The caller must be a registered peer node (X-Peer-* signature headers);
    trust score and locality for audience enforcement come from the local
    registry record for the authenticated peer, never from the request.
    Only bundles that pass audience enforcement will be returned, and each
    bundle served has its hop count incremented and persisted.

    Request body:
    - bundle_ids: List of bundle IDs to request
    """
    try:
        bundles_to_send = []

        for bundle_id in bundle_ids:
            bundle = await QueueManager.get_bundle(bundle_id)
            if not bundle:
                continue

            # Check if we can forward this bundle to the peer and record
            # the custody transfer (hop count increment + persist)
            can_forward, reason = await forwarding_service.forward_bundle(
                bundle,
                peer.trust_score,
                peer.is_local
            )

            if can_forward:
                bundles_to_send.append(bundle)

        return SyncResponse(
            bundles=bundles_to_send,
            total_count=len(bundles_to_send)
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to request bundles: {str(e)}")


@router.post("/push", response_model=dict)
async def push_bundles(
    bundles: List[Bundle],
    service: BundleService = Depends(get_bundle_service),
    cache_service: CacheService = Depends(get_cache_service)
):
    """
    Receive multiple bundles pushed by a peer during sync.

    Each bundle will be validated and added to inbox if valid.
    Invalid bundles go to quarantine.

    This is a batch version of POST /bundles/receive.
    """
    try:
        results = []
        accepted = 0
        rejected = 0

        for bundle in bundles:
            # Check cache budget before accepting
            bundle_size = len(str(bundle.payload))
            can_accept = await cache_service.can_accept_bundle(bundle_size)

            if not can_accept:
                results.append({
                    "bundle_id": bundle.bundleId,
                    "success": False,
                    "reason": "Cache budget exceeded"
                })
                rejected += 1
                continue

            # Receive bundle
            success, message = await service.receive_bundle(bundle)
            results.append({
                "bundle_id": bundle.bundleId,
                "success": success,
                "reason": message
            })

            if success:
                accepted += 1
            else:
                rejected += 1

        return {
            "total_received": len(bundles),
            "accepted": accepted,
            "rejected": rejected,
            "results": results
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to push bundles: {str(e)}")


@router.get("/pull", response_model=SyncResponse)
async def pull_bundles(
    max_bundles: int = 100,
    peer: PeerIdentity = Depends(require_peer_auth),
    forwarding_service: ForwardingService = Depends(get_forwarding_service)
):
    """
    Pull bundles ready for forwarding to a peer.

    The caller must be a registered peer node (X-Peer-* signature headers).
    Trust score and locality for audience enforcement come from the local
    registry record for the authenticated peer, never from the request.
    Bundles at their hop limit are not returned; each bundle served has
    its hop count incremented and persisted.

    Query parameters:
    - max_bundles: Maximum number of bundles to return (default: 100)

    Returns bundles ordered by priority (emergency first).
    """
    try:
        # Get bundles ready for forwarding
        candidates = await forwarding_service.get_bundles_for_forwarding(max_bundles)

        # Filter by audience enforcement and record custody transfers
        bundles_to_send = []
        for bundle in candidates:
            can_forward, reason = await forwarding_service.forward_bundle(
                bundle,
                peer.trust_score,
                peer.is_local
            )

            if can_forward:
                bundles_to_send.append(bundle)

        return SyncResponse(
            bundles=bundles_to_send,
            total_count=len(bundles_to_send)
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to pull bundles: {str(e)}")


@router.get("/stats", response_model=dict)
async def get_sync_stats(
    cache_service: CacheService = Depends(get_cache_service),
    forwarding_service: ForwardingService = Depends(get_forwarding_service)
):
    """
    Get comprehensive sync statistics.

    Includes:
    - Cache usage and budget
    - Queue counts
    - Forwarding queue breakdown by priority
    """
    try:
        cache_stats = await cache_service.get_cache_stats()
        forwarding_stats = await forwarding_service.get_forwarding_stats()

        return {
            "cache": cache_stats,
            "forwarding": forwarding_stats
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to get stats: {str(e)}")


# --- Peer node registry management -------------------------------------
#
# The local operator records which peer nodes this node knows: their
# Ed25519 public key, a trust score, and whether they are in the local
# community. Sync endpoints derive peer trust from these records only.


@router.post("/peers", response_model=PeerRecord)
async def register_peer(
    record: PeerRegister,
    current_user: User = Depends(require_auth)
):
    """
    Record (or update) a peer node in the local registry.

    The peer's public key is obtained out-of-band; this endpoint stores it
    with the trust score and locality the operator assigns.
    """
    return await PeerRegistry.register_peer(
        peer_id=record.peer_id,
        public_key_pem=record.public_key,
        trust_score=record.trust_score,
        is_local=record.is_local
    )


@router.get("/peers", response_model=List[PeerRecord])
async def list_peers(
    current_user: User = Depends(require_auth)
):
    """List the peer nodes recorded in the local registry."""
    return await PeerRegistry.list_peers()


@router.delete("/peers/{peer_id}")
async def delete_peer(
    peer_id: str,
    current_user: User = Depends(require_auth)
):
    """Remove a peer node from the local registry (revocation)."""
    if not await PeerRegistry.delete_peer(peer_id):
        raise HTTPException(status_code=404, detail="Unknown peer")
    return {"success": True, "peer_id": peer_id}
