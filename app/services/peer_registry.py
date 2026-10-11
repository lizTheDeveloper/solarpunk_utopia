"""
Peer registry: the local node's records of mesh peer nodes.

A peer node is identified by its Ed25519 public key, which the local
operator records here together with a trust score and locality flag.
Audience enforcement on /sync/* derives trust and locality from these
records only — never from values the caller sends (GAP-164).

The nonce table gives signed peer requests replay protection: a signed
request's nonce may be used at most once within the signature window.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from ..models.peer import PeerRecord
from ..database.db import get_db

logger = logging.getLogger(__name__)

# How far a peer-signed request's timestamp may be from the local clock.
PEER_SIGNATURE_WINDOW = timedelta(seconds=300)


class PeerRegistry:
    """Local node's records of known peer nodes."""

    @staticmethod
    async def register_peer(
        peer_id: str,
        public_key_pem: str,
        trust_score: float = 0.5,
        is_local: bool = False,
    ) -> PeerRecord:
        """Record a peer node (upsert: re-registering updates the record)."""
        db = await get_db()
        now = datetime.now(timezone.utc).isoformat()
        await db.execute(
            """
            INSERT INTO peers (peer_id, public_key, trust_score, is_local, registered_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(peer_id) DO UPDATE SET
                public_key = excluded.public_key,
                trust_score = excluded.trust_score,
                is_local = excluded.is_local
            """,
            (peer_id, public_key_pem, trust_score, int(is_local), now),
        )
        await db.commit()
        record = await PeerRegistry.get_peer(peer_id)
        assert record is not None
        return record

    @staticmethod
    async def get_peer(peer_id: str) -> Optional[PeerRecord]:
        db = await get_db()
        cursor = await db.execute(
            """
            SELECT peer_id, public_key, trust_score, is_local, registered_at
            FROM peers WHERE peer_id = ?
            """,
            (peer_id,),
        )
        row = await cursor.fetchone()
        if not row:
            return None
        return PeerRecord(
            peer_id=row["peer_id"],
            public_key=row["public_key"],
            trust_score=row["trust_score"],
            is_local=bool(row["is_local"]),
            registered_at=datetime.fromisoformat(row["registered_at"]),
        )

    @staticmethod
    async def list_peers() -> List[PeerRecord]:
        db = await get_db()
        cursor = await db.execute(
            "SELECT peer_id, public_key, trust_score, is_local, registered_at "
            "FROM peers ORDER BY peer_id"
        )
        rows = await cursor.fetchall()
        return [
            PeerRecord(
                peer_id=row["peer_id"],
                public_key=row["public_key"],
                trust_score=row["trust_score"],
                is_local=bool(row["is_local"]),
                registered_at=datetime.fromisoformat(row["registered_at"]),
            )
            for row in rows
        ]

    @staticmethod
    async def delete_peer(peer_id: str) -> bool:
        """Remove a peer record (node revoked). Returns True if it existed."""
        db = await get_db()
        cursor = await db.execute(
            "DELETE FROM peers WHERE peer_id = ?", (peer_id,)
        )
        await db.commit()
        return cursor.rowcount > 0

    @staticmethod
    async def nonce_used(nonce: str) -> bool:
        db = await get_db()
        cursor = await db.execute(
            "SELECT 1 FROM peer_nonces WHERE nonce = ? LIMIT 1", (nonce,)
        )
        return (await cursor.fetchone()) is not None

    @staticmethod
    async def record_nonce(peer_id: str, nonce: str) -> None:
        """Record a used nonce and drop ones outside the replay window."""
        db = await get_db()
        now = datetime.now(timezone.utc)
        await db.execute(
            "INSERT OR IGNORE INTO peer_nonces (nonce, peer_id, used_at) "
            "VALUES (?, ?, ?)",
            (nonce, peer_id, now.isoformat()),
        )
        await db.execute(
            "DELETE FROM peer_nonces WHERE used_at < ?",
            ((now - PEER_SIGNATURE_WINDOW * 2).isoformat(),),
        )
        await db.commit()
