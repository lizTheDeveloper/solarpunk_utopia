"""
Peer node records.

A peer node's identity on the mesh is its Ed25519 public key. The local
node keeps a registry of known peers (peer_id -> key, trust score,
locality). Audience enforcement on the sync API derives trust and
locality from these local records only — never from values the caller
sends in the request (GAP-164).
"""
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def _validate_ed25519_public_key_pem(value: str) -> str:
    try:
        key = serialization.load_pem_public_key(value.encode("utf-8"))
    except Exception as e:
        raise ValueError(f"public_key must be a PEM-encoded public key: {e}")
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("public_key must be an Ed25519 public key")
    return value


class PeerRecord(BaseModel):
    """The local node's record of a known peer node."""
    peer_id: str
    public_key: str
    trust_score: float = Field(ge=0.0, le=1.0)
    is_local: bool = False
    registered_at: datetime


class PeerRegister(BaseModel):
    """Operator request to record (or update) a peer node."""
    peer_id: str = Field(min_length=1, max_length=200)
    public_key: str
    trust_score: float = Field(default=0.5, ge=0.0, le=1.0)
    is_local: bool = False

    @field_validator("public_key")
    @classmethod
    def _valid_public_key(cls, v: str) -> str:
        return _validate_ed25519_public_key_pem(v)
