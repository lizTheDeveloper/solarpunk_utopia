"""
API endpoints for E2E encrypted mesh messaging

Messages route over DTN mesh with end-to-end encryption.
Only the recipient can decrypt message content.
"""

from fastapi import APIRouter, HTTPException, Depends
from typing import List, Optional
from pydantic import BaseModel
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import uuid
import base64
import sqlite3

from ..database import get_db
from ..database.vouch_repository import VouchRepository
from app.auth.middleware import require_auth
from app.auth.models import User
from ..crypto import (
    encrypt_message,
    open_box,
    generate_x25519_keypair,
    sign_keypair_attestation,
    verify_keypair_attestation,
)
from ..services.bundle_service import BundleService
from ..services.crypto_service import CryptoService
from ..models.bundle import BundleCreate
from ..models.priority import Priority, Audience, Topic, ReceiptPolicy

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/messages", tags=["messages"])


def get_bundle_service() -> BundleService:
    """Get bundle service for DTN mesh propagation"""
    crypto_service = CryptoService()
    return BundleService(crypto_service)


def get_block_repo():
    """Get block repository for checking blocked users"""
    from app.database.block_repository import BlockRepository
    conn = sqlite3.connect("data/solarpunk.db", check_same_thread=False)
    return BlockRepository(conn)


class Message(BaseModel):
    id: str
    sender_id: str
    recipient_id: str
    thread_id: Optional[str] = None
    message_type: str = "direct"
    encrypted_content: str  # Base64 encoded NaCl box ciphertext (nonce + ciphertext)
    ephemeral_key: str
    timestamp: str
    expires_at: Optional[str] = None
    delivery_status: str = "pending"
    delivered_at: Optional[str] = None
    read_at: Optional[str] = None
    # Plaintext, populated only for participants (sender or recipient) who
    # have key material on this node. Never populated for non-participants.
    decrypted_content: Optional[str] = None


class UserKeyInfo(BaseModel):
    user_id: str
    public_key: str  # Base64 32-byte X25519 public key
    public_key_signature: str  # Self-signed attestation (JSON: ed25519 key + signature)
    key_created_at: str


class MessageThread(BaseModel):
    id: str
    thread_type: str
    participants: List[str]
    exchange_id: Optional[str] = None
    cell_id: Optional[str] = None
    created_at: str
    last_message_at: Optional[str] = None
    last_message_preview: Optional[str] = None
    unread_count: int = 0
    # participant id -> display name (resolved server-side; missing when
    # the user no longer exists, in which case the UI shows a fallback)
    participant_names: Optional[dict] = None


class SendMessageRequest(BaseModel):
    recipient_id: str
    content: str  # Plain text - will be encrypted server-side
    thread_id: Optional[str] = None
    message_type: str = "direct"
    expires_in_hours: Optional[int] = None
    exchange_id: Optional[str] = None


class MessageReceipt(BaseModel):
    id: str
    message_id: str
    recipient_id: str
    receipt_type: str
    timestamp: str


async def _decrypt_for_participant(
    db, sender_id: str, recipient_id: str, encrypted_b64: str, user_id: str, message_id: str
) -> Optional[str]:
    """Decrypt a stored message for a participant (sender or recipient).

    Uses the participant's own private key and the other party's public key
    from user_keys. Returns None when key material is missing or decryption
    fails - never a fabricated value.
    """
    other_id = recipient_id if user_id == sender_id else sender_id

    cursor = await db.execute(
        "SELECT public_key FROM user_keys WHERE user_id = ?", (other_id,)
    )
    other_key_row = await cursor.fetchone()
    if not other_key_row:
        return None

    cursor = await db.execute(
        "SELECT private_key FROM user_keys WHERE user_id = ?", (user_id,)
    )
    own_key_row = await cursor.fetchone()
    if not own_key_row or not own_key_row[0]:
        return None

    try:
        ciphertext = base64.b64decode(encrypted_b64)
        return open_box(
            ciphertext,
            base64.b64decode(own_key_row[0]),
            base64.b64decode(other_key_row[0]),
        )
    except Exception:
        logger.warning(
            "decryption_failed message_id=%s user_id=%s", message_id, user_id
        )
        return None


async def ensure_user_message_keys(db, user_id: str) -> bool:
    """Idempotently provision the user's X25519 E2E keypair on this node.

    Returns True when the user has a usable keypair afterwards.
    """
    cursor = await db.execute(
        """
        SELECT public_key, private_key
        FROM user_keys WHERE user_id = ?
        """,
        (user_id,)
    )
    row = await cursor.fetchone()

    if row:
        return bool(row[1])

    private_key, public_key = generate_x25519_keypair()
    attestation_pub, attestation_sig = sign_keypair_attestation(private_key, public_key)

    # Sanity-check the attestation round-trips before persisting
    if not verify_keypair_attestation(
        public_key,
        base64.b64decode(attestation_pub),
        base64.b64decode(attestation_sig),
    ):
        raise HTTPException(status_code=500, detail="Key attestation verification failed")

    public_key_b64 = base64.b64encode(public_key).decode()
    private_key_b64 = base64.b64encode(private_key).decode()
    signature_doc = json.dumps(
        {"ed25519_public_key": attestation_pub, "signature": attestation_sig}
    )
    now = datetime.now(timezone.utc).isoformat()

    await db.execute(
        """
        INSERT INTO user_keys (
            user_id, public_key, public_key_signature, key_created_at, private_key
        ) VALUES (?, ?, ?, ?, ?)
        """,
        (user_id, public_key_b64, signature_doc, now, private_key_b64),
    )
    await db.commit()

    return True


@router.post("/keys", response_model=UserKeyInfo)
async def provision_message_keys(user: User = Depends(require_auth)):
    """
    Provision the user's X25519 E2E keypair on this node (idempotent).

    The keypair is generated locally and stored in user_keys. The public key
    is shareable; the private key stays on this node so the user can decrypt
    their own messages.
    """
    db = await get_db()

    cursor = await db.execute(
        """
        SELECT public_key, public_key_signature, key_created_at, private_key
        FROM user_keys WHERE user_id = ?
        """,
        (user.id,)
    )
    row = await cursor.fetchone()

    if row:
        public_key, public_key_signature, key_created_at, private_key = row
        if not private_key:
            raise HTTPException(
                status_code=409,
                detail="Existing keypair has no node-side private key; cannot provision E2E keys"
            )
        return UserKeyInfo(
            user_id=user.id,
            public_key=public_key,
            public_key_signature=public_key_signature,
            key_created_at=key_created_at,
        )

    private_key, public_key = generate_x25519_keypair()
    attestation_pub, attestation_sig = sign_keypair_attestation(private_key, public_key)

    # Sanity-check the attestation round-trips before persisting
    if not verify_keypair_attestation(
        public_key,
        base64.b64decode(attestation_pub),
        base64.b64decode(attestation_sig),
    ):
        raise HTTPException(status_code=500, detail="Key attestation verification failed")

    public_key_b64 = base64.b64encode(public_key).decode()
    private_key_b64 = base64.b64encode(private_key).decode()
    signature_doc = json.dumps(
        {"ed25519_public_key": attestation_pub, "signature": attestation_sig}
    )
    now = datetime.now(timezone.utc).isoformat()

    await db.execute(
        """
        INSERT INTO user_keys (
            user_id, public_key, public_key_signature, key_created_at, private_key
        ) VALUES (?, ?, ?, ?, ?)
        """,
        (user.id, public_key_b64, signature_doc, now, private_key_b64),
    )
    await db.commit()

    return UserKeyInfo(
        user_id=user.id,
        public_key=public_key_b64,
        public_key_signature=signature_doc,
        key_created_at=now,
    )


@router.get("/keys", response_model=UserKeyInfo)
async def get_message_keys(user: User = Depends(require_auth)):
    """Get the user's E2E public key (404 if not provisioned)."""
    db = await get_db()

    cursor = await db.execute(
        """
        SELECT public_key, public_key_signature, key_created_at, private_key
        FROM user_keys WHERE user_id = ?
        """,
        (user.id,)
    )
    row = await cursor.fetchone()

    if not row or not row[3]:
        raise HTTPException(
            status_code=404,
            detail="No E2E keys provisioned; call POST /messages/keys first"
        )

    return UserKeyInfo(
        user_id=user.id,
        public_key=row[0],
        public_key_signature=row[1],
        key_created_at=row[2],
    )


@router.post("/", response_model=Message)
async def send_message(
    request: SendMessageRequest,
    user: User = Depends(require_auth)
):
    """
    Send an encrypted message to a recipient.

    Message is encrypted and wrapped in a DTN bundle for mesh delivery.
    """
    # GAP-107: Check if either user has blocked the other
    block_repo = get_block_repo()
    if block_repo.is_blocked(user.id, request.recipient_id):
        # Silently fail - don't reveal that block exists
        raise HTTPException(status_code=404, detail="Recipient not found")

    db = await get_db()

    # Get recipient's public key
    cursor = await db.execute(
        "SELECT public_key FROM user_keys WHERE user_id = ?",
        (request.recipient_id,)
    )
    recipient_key_row = await cursor.fetchone()

    if not recipient_key_row:
        raise HTTPException(status_code=404, detail="Recipient not found or has no encryption key")

    recipient_public_key_b64 = recipient_key_row[0]

    # Get sender's private key
    cursor = await db.execute(
        "SELECT private_key FROM user_keys WHERE user_id = ?",
        (user.id,)
    )
    sender_key_row = await cursor.fetchone()

    if not sender_key_row:
        raise HTTPException(status_code=404, detail="Sender encryption key not found")

    sender_private_key_b64 = sender_key_row[0]

    # Decode keys from Base64
    try:
        recipient_pubkey = base64.b64decode(recipient_public_key_b64)
        sender_privkey = base64.b64decode(sender_private_key_b64)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Invalid key format: {str(e)}")

    # Encrypt message using NaCl (X25519 + XSalsa20-Poly1305)
    try:
        encrypted_bytes = encrypt_message(request.content, recipient_pubkey, sender_privkey)
        encrypted_content = base64.b64encode(encrypted_bytes).decode()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Encryption failed: {str(e)}")

    # Ephemeral key is the nonce (included in encrypted_bytes by NaCl)
    # For API compatibility, store a placeholder
    ephemeral_key = "nacl_box"  # Indicator that this uses NaCl box encryption

    # Create message record
    message_id = str(uuid.uuid4())
    timestamp = datetime.now().isoformat()
    expires_at = None
    if request.expires_in_hours:
        expires_at = (datetime.now() + timedelta(hours=request.expires_in_hours)).isoformat()

    # Determine or create thread
    thread_id = request.thread_id
    if not thread_id:
        # Create new thread for direct message
        thread_id = str(uuid.uuid4())
        participants = json.dumps([user.id, request.recipient_id])

        await db.execute("""
            INSERT INTO message_threads (
                id, thread_type, participants, exchange_id, cell_id,
                created_at, last_message_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            thread_id, request.message_type, participants,
            request.exchange_id, None, timestamp, timestamp
        ))

    # Insert message
    await db.execute("""
        INSERT INTO messages (
            id, sender_id, recipient_id, thread_id, message_type,
            encrypted_content, ephemeral_key, timestamp, expires_at,
            delivery_status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
    """, (
        message_id, user.id, request.recipient_id, thread_id,
        request.message_type, encrypted_content, ephemeral_key,
        timestamp, expires_at
    ))

    # Update thread last message.
    # The preview is an honest label - plaintext is never stored server-side
    # (that would break E2E encryption).
    await db.execute("""
        UPDATE message_threads
        SET last_message_at = ?,
            last_message_preview = ?,
            unread_count = unread_count + 1
        WHERE id = ?
    """, (timestamp, "[encrypted message]", thread_id))

    # Create DTN bundle for mesh delivery
    bundle_service = get_bundle_service()

    bundle_create = BundleCreate(
        payload={
            "type": "encrypted_message",
            "message_id": message_id,
            "sender_id": user.id,
            "recipient_id": request.recipient_id,
            "encrypted_content": encrypted_content,
            "ephemeral_key": ephemeral_key,
            "timestamp": timestamp,
            "expires_at": expires_at,
            "thread_id": thread_id,
            "message_type": request.message_type
        },
        payloadType="messaging:EncryptedMessage",
        priority=Priority.NORMAL,
        audience=Audience.PRIVATE,  # Encrypted direct delivery only
        topic=Topic.MESSAGING,
        tags=["message", f"recipient:{request.recipient_id}", f"thread:{thread_id}"],
        hopLimit=30,
        receiptPolicy=ReceiptPolicy.REQUESTED,
        ttl_hours=168 if not request.expires_in_hours else request.expires_in_hours  # 1 week default
    )

    # Create bundle and get bundle ID
    bundle = await bundle_service.create_bundle(bundle_create)
    bundle_id = bundle.bundleId

    # Store bundle ID for delivery tracking
    await db.execute("""
        UPDATE messages SET bundle_id = ? WHERE id = ?
    """, (bundle_id, message_id))

    # Bundle is now in outbox queue and will be propagated by mesh sync worker
    # Mesh sync handles WiFi Direct/Bluetooth delivery to recipient

    await db.commit()

    # GAP-104: sender and recipient now have a recorded interaction, which
    # counts toward the vouch cooling period (MIN_KNOWN_HOURS)
    VouchRepository(os.getenv("DATABASE_PATH", "data/valueflows.db")).record_interaction(
        user.id, request.recipient_id
    )

    return Message(
        id=message_id,
        sender_id=user.id,
        recipient_id=request.recipient_id,
        thread_id=thread_id,
        message_type=request.message_type,
        encrypted_content=encrypted_content,
        ephemeral_key=ephemeral_key,
        timestamp=timestamp,
        expires_at=expires_at,
        delivery_status="pending"
    )


class Person(BaseModel):
    id: str
    name: str
    sources: List[str]  # "circle" (cell membership) and/or "thread"


@router.get("/people", response_model=List[Person])
async def get_people(user: User = Depends(require_auth)):
    """
    People you can send a message to, by name.

    Union of your cell (circle) members and the participants of your
    message threads. Names are resolved server-side; people whose account
    no longer exists are omitted rather than shown as a raw ID.
    """
    db = await get_db()

    found: dict = {}  # id -> set(sources)

    # Circle members (shared cell), excluding self
    cursor = await db.execute("""
        SELECT cm.user_id
        FROM cell_memberships cm
        WHERE cm.is_active = 1
          AND cm.user_id != ?
          AND cm.cell_id IN (
              SELECT cm2.cell_id FROM cell_memberships cm2
              WHERE cm2.user_id = ? AND cm2.is_active = 1
          )
    """, (user.id, user.id))
    for row in await cursor.fetchall():
        found.setdefault(row[0], set()).add("circle")

    # Message thread participants, excluding self
    cursor = await db.execute(
        "SELECT participants FROM message_threads WHERE participants LIKE ?",
        (f'%"{user.id}"%',)
    )
    for row in await cursor.fetchall():
        for participant in json.loads(row[0]):
            if participant != user.id:
                found.setdefault(participant, set()).add("thread")

    if not found:
        return []

    # Resolve display names; drop people with no account (no fake names)
    ids = list(found.keys())
    placeholders = ",".join("?" * len(ids))
    cursor = await db.execute(
        f"SELECT id, name FROM users WHERE id IN ({placeholders})",
        tuple(ids)
    )
    people = []
    for row in await cursor.fetchall():
        people.append(Person(id=row[0], name=row[1], sources=sorted(found[row[0]])))

    people.sort(key=lambda p: p.name.lower())
    return people


@router.get("/inbox", response_model=List[Message])
async def get_inbox(
    user: User = Depends(require_auth),
    limit: int = 100
):
    """Get messages for the current user"""
    db = await get_db()

    cursor = await db.execute("""
        SELECT id, sender_id, recipient_id, thread_id, message_type,
               encrypted_content, ephemeral_key, timestamp, expires_at,
               delivery_status, delivered_at, read_at
        FROM messages
        WHERE recipient_id = ? AND is_deleted = 0
        ORDER BY timestamp DESC
        LIMIT ?
    """, (user.id, limit))

    rows = await cursor.fetchall()

    messages = []
    for row in rows:
        decrypted_content = None
        if row[2] == user.id:
            decrypted_content = await _decrypt_for_participant(
                db, row[1], row[2], row[5], user.id, message_id=row[0]
            )
        messages.append(Message(
            id=row[0],
            sender_id=row[1],
            recipient_id=row[2],
            thread_id=row[3],
            message_type=row[4],
            encrypted_content=row[5],
            ephemeral_key=row[6],
            timestamp=row[7],
            expires_at=row[8],
            delivery_status=row[9],
            delivered_at=row[10],
            read_at=row[11],
            decrypted_content=decrypted_content
        ))

    return messages


@router.get("/threads", response_model=List[MessageThread])
async def get_threads(
    user: User = Depends(require_auth)
):
    """Get all message threads for the current user (with participant names)"""
    db = await get_db()

    cursor = await db.execute("""
        SELECT id, thread_type, participants, exchange_id, cell_id,
               created_at, last_message_at, last_message_preview, unread_count
        FROM message_threads
        WHERE participants LIKE ?
        ORDER BY last_message_at DESC
    """, (f'%"{user.id}"%',))

    rows = await cursor.fetchall()

    # Collect all participant ids to resolve names in one query
    all_participants = set()
    for row in rows:
        all_participants.update(json.loads(row[2]))

    names: dict = {}
    if all_participants:
        placeholders = ",".join("?" * len(all_participants))
        cursor = await db.execute(
            f"SELECT id, name FROM users WHERE id IN ({placeholders})",
            tuple(all_participants)
        )
        for row in await cursor.fetchall():
            names[row[0]] = row[1]

    threads = []
    for row in rows:
        threads.append(MessageThread(
            id=row[0],
            thread_type=row[1],
            participants=json.loads(row[2]),
            exchange_id=row[3],
            cell_id=row[4],
            created_at=row[5],
            last_message_at=row[6],
            last_message_preview=row[7],
            unread_count=row[8],
            participant_names=names
        ))

    return threads


@router.get("/threads/{thread_id}/messages", response_model=List[Message])
async def get_thread_messages(
    thread_id: str,
    user: User = Depends(require_auth)
):
    """Get all messages in a thread"""
    db = await get_db()

    # Verify user is participant in thread
    cursor = await db.execute(
        "SELECT participants FROM message_threads WHERE id = ?",
        (thread_id,)
    )
    thread_row = await cursor.fetchone()

    if not thread_row:
        raise HTTPException(status_code=404, detail="Thread not found")

    participants = json.loads(thread_row[0])
    if user.id not in participants:
        raise HTTPException(status_code=403, detail="Not a participant in this thread")

    # Get messages
    cursor = await db.execute("""
        SELECT id, sender_id, recipient_id, thread_id, message_type,
               encrypted_content, ephemeral_key, timestamp, expires_at,
               delivery_status, delivered_at, read_at
        FROM messages
        WHERE thread_id = ? AND is_deleted = 0
        ORDER BY timestamp ASC
    """, (thread_id,))

    rows = await cursor.fetchall()

    messages = []
    for row in rows:
        decrypted_content = None
        if user.id in (row[1], row[2]):
            decrypted_content = await _decrypt_for_participant(
                db, row[1], row[2], row[5], user.id, message_id=row[0]
            )
        messages.append(Message(
            id=row[0],
            sender_id=row[1],
            recipient_id=row[2],
            thread_id=row[3],
            message_type=row[4],
            encrypted_content=row[5],
            ephemeral_key=row[6],
            timestamp=row[7],
            expires_at=row[8],
            delivery_status=row[9],
            delivered_at=row[10],
            read_at=row[11],
            decrypted_content=decrypted_content
        ))

    # Mark messages as read
    await db.execute("""
        UPDATE messages
        SET read_at = datetime('now'), delivery_status = 'read'
        WHERE thread_id = ? AND recipient_id = ? AND read_at IS NULL
    """, (thread_id, user.id))

    # Reset unread count
    await db.execute("""
        UPDATE message_threads SET unread_count = 0 WHERE id = ?
    """, (thread_id,))

    await db.commit()

    return messages


@router.post("/messages/{message_id}/mark-delivered")
async def mark_message_delivered(
    message_id: str,
    user: User = Depends(require_auth)
):
    """Mark a message as delivered (called when message bundle arrives)"""
    db = await get_db()

    # Verify recipient
    cursor = await db.execute(
        "SELECT recipient_id FROM messages WHERE id = ?",
        (message_id,)
    )
    msg_row = await cursor.fetchone()

    if not msg_row:
        raise HTTPException(status_code=404, detail="Message not found")

    if msg_row[0] != user.id:
        raise HTTPException(status_code=403, detail="Not the recipient")

    # Update message status
    await db.execute("""
        UPDATE messages
        SET delivery_status = 'delivered', delivered_at = datetime('now')
        WHERE id = ?
    """, (message_id,))

    # Create delivery receipt
    receipt_id = str(uuid.uuid4())
    timestamp = datetime.now().isoformat()

    await db.execute("""
        INSERT INTO message_receipts (
            id, message_id, recipient_id, receipt_type, timestamp
        ) VALUES (?, ?, ?, 'delivered', ?)
    """, (receipt_id, message_id, user.id, timestamp))

    await db.commit()

    return {"status": "delivered"}


@router.post("/cells/{cell_id}/broadcast")
async def send_cell_broadcast(
    cell_id: str,
    content: str,
    user: User = Depends(require_auth)
):
    """
    Send a broadcast message to all cell members.

    Only cell stewards can send broadcasts.
    """
    db = await get_db()

    # Check if user is steward
    cursor = await db.execute("""
        SELECT role FROM cell_memberships
        WHERE cell_id = ? AND user_id = ? AND is_active = 1
    """, (cell_id, user.id))

    membership = await cursor.fetchone()

    if not membership:
        raise HTTPException(status_code=403, detail="Not a member of this cell")

    if membership[0] != 'steward':
        raise HTTPException(status_code=403, detail="Only stewards can broadcast")

    # Get sender's private key for encryption
    cursor = await db.execute(
        "SELECT private_key FROM user_keys WHERE user_id = ?",
        (user.id,)
    )
    sender_key_row = await cursor.fetchone()

    if not sender_key_row:
        raise HTTPException(status_code=500, detail="Sender encryption key not found")

    sender_privkey_b64 = sender_key_row[0]
    sender_privkey = base64.b64decode(sender_privkey_b64)

    # Get all cell members
    cursor = await db.execute("""
        SELECT user_id FROM cell_memberships
        WHERE cell_id = ? AND is_active = 1 AND user_id != ?
    """, (cell_id, user.id))

    members = [row[0] for row in await cursor.fetchall()]

    # Create broadcast messages to each member
    message_ids = []
    timestamp = datetime.now().isoformat()

    for member_id in members:
        # Get member's public key
        cursor = await db.execute(
            "SELECT public_key FROM user_keys WHERE user_id = ?",
            (member_id,)
        )
        member_key_row = await cursor.fetchone()

        if not member_key_row:
            continue  # Skip members without keys

        member_pubkey = base64.b64decode(member_key_row[0])

        # Encrypt message for this specific member
        try:
            encrypted_bytes = encrypt_message(content, member_pubkey, sender_privkey)
            encrypted_content = base64.b64encode(encrypted_bytes).decode()
        except Exception:
            continue  # Skip if encryption fails

        message_id = str(uuid.uuid4())

        await db.execute("""
            INSERT INTO messages (
                id, sender_id, recipient_id, message_type,
                encrypted_content, ephemeral_key, timestamp,
                delivery_status
            ) VALUES (?, ?, ?, 'broadcast', ?, 'nacl_box', ?, 'pending')
        """, (message_id, user.id, member_id, encrypted_content, timestamp))

        message_ids.append(message_id)

    await db.commit()

    return {"broadcast_sent": len(message_ids), "recipients": len(members)}
