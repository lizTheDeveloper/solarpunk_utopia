"""
Peer authentication for node-to-node DTN sync (/sync/*).

Callers of /sync/* are PEER NODES, not users, so require_auth (user
sessions) is the wrong tool. A peer proves its node identity by signing
the request with its node Ed25519 key; the signature is checked against
the public key the local operator recorded for that peer
(PeerRegistry). The trust score and locality used for audience
enforcement come from that local record, never from caller-supplied
query parameters (GAP-164, GAP-178).

Signed payload (Ed25519 signature, base64-encoded):

    {METHOD} {target} {timestamp} {nonce} {sha256_hex(request_body)}

- METHOD:    uppercase HTTP method (GET, POST, ...)
- target:    the request target as sent: path plus "?query" when a query
             string is present (e.g. "/sync/pull?max_bundles=100")
- timestamp: ISO-8601 UTC; the request is refused if it is outside a
             300-second window of the local clock
- nonce:     per-request random value; refused if already used (replay)
- body hash: hex sha256 of the raw request body (empty body for GETs)

Request headers:
    X-Peer-Id:        peer's node id (a key in the local registry)
    X-Peer-Signature: base64 Ed25519 signature over the signed payload
    X-Peer-Nonce:     per-request nonce
    X-Peer-Timestamp: ISO-8601 UTC timestamp
"""
import hashlib
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException, Request
from pydantic import BaseModel

from ..models.peer import PeerRecord
from ..services.peer_registry import PEER_SIGNATURE_WINDOW, PeerRegistry
from ..services.crypto_service import verify_ed25519_signature

logger = logging.getLogger(__name__)


class PeerIdentity(BaseModel):
    """An authenticated peer node, from the local registry record."""
    peer_id: str
    trust_score: float
    is_local: bool


def _request_target(request: Request) -> str:
    """The request target as sent: path plus ?query when present."""
    raw_path = request.scope.get("raw_path")
    path = raw_path.decode("latin-1") if raw_path else request.url.path
    query = request.url.query
    return f"{path}?{query}" if query else path


def _signed_payload(
    method: str, target: str, timestamp: str, nonce: str, body: bytes
) -> str:
    return f"{method} {target} {timestamp} {nonce} {hashlib.sha256(body).hexdigest()}"


async def require_peer_auth(request: Request) -> PeerIdentity:
    """
    Require a valid peer signature. FastAPI dependency for /sync/*.

    Raises:
        401 if the peer headers are missing, the timestamp is malformed or
            outside the window, or the signature does not verify.
        403 if the peer is not in the local registry, or its nonce was
            already used (replay).
    """
    peer_id: Optional[str] = request.headers.get("X-Peer-Id")
    signature_b64: Optional[str] = request.headers.get("X-Peer-Signature")
    nonce: Optional[str] = request.headers.get("X-Peer-Nonce")
    timestamp: Optional[str] = request.headers.get("X-Peer-Timestamp")

    if not (peer_id and signature_b64 and nonce and timestamp):
        raise HTTPException(status_code=401, detail="Peer authentication required")

    try:
        ts = datetime.fromisoformat(timestamp)
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid peer timestamp")
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    if abs(datetime.now(timezone.utc) - ts) > PEER_SIGNATURE_WINDOW:
        raise HTTPException(status_code=401, detail="Peer signature outside time window")

    record: Optional[PeerRecord] = await PeerRegistry.get_peer(peer_id)
    if record is None:
        logger.warning(f"Sync request from unknown peer {peer_id!r} refused")
        raise HTTPException(status_code=403, detail="Unknown peer")

    body = await request.body()
    payload = _signed_payload(
        request.method.upper(), _request_target(request), timestamp, nonce, body
    )
    if not verify_ed25519_signature(payload, signature_b64, record.public_key):
        logger.warning(f"Invalid peer signature from {peer_id!r}")
        raise HTTPException(status_code=401, detail="Invalid peer signature")

    if await PeerRegistry.nonce_used(nonce):
        logger.warning(f"Replayed peer request from {peer_id!r} refused")
        raise HTTPException(status_code=403, detail="Replayed peer request")
    await PeerRegistry.record_nonce(peer_id, nonce)

    return PeerIdentity(
        peer_id=record.peer_id,
        trust_score=record.trust_score,
        is_local=record.is_local,
    )
