"""
PIN hashing for auto-lock re-authentication (GAP-108)

Short user PINs are high-risk if stored naively, so we use PBKDF2-HMAC-SHA256
with a per-user random salt. Storage format: "{iterations}${salt_hex}${digest_hex}".
"""

import hashlib
import hmac
import secrets

PBKDF2_ITERATIONS = 100_000
_SALT_BYTES = 16


def _derive(pin: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iterations)


def hash_pin(pin: str) -> str:
    """Hash a raw PIN for storage. Returns "iterations$salt_hex$digest_hex"."""
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = _derive(pin, salt, PBKDF2_ITERATIONS)
    return f"{PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_stored_pin(stored: str, pin: str) -> bool:
    """Constant-time check of a raw PIN against a stored hash.

    Returns False (rather than raising) on malformed stored values.
    """
    try:
        iterations_s, salt_hex, digest_hex = stored.split("$")
        iterations = int(iterations_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, AttributeError):
        return False

    candidate = _derive(pin, salt, iterations)
    return hmac.compare_digest(candidate, expected)
