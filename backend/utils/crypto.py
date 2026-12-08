"""Security primitives (design 5.1, 7.4, 7.5; Req 11.1, 11.9).

All randomness comes from the ``secrets`` module (OS CSPRNG). The ``random``
module must not be used for anything security-related.

- ``mobile_hash``: HMAC-SHA256(mobile_pepper, E.164 number), used as the
  DynamoDB key instead of the plaintext number.
- ``token_hash``: SHA-256 of an opaque token (refresh tokens are stored hashed).
- ``constant_time_equals``: timing-safe comparison.
- ``generate_token`` / ``new_uuid``: opaque random identifiers.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from typing import Union

BytesLike = Union[str, bytes]

MIN_KEY_BYTES = 32  # 256 bits


def _to_bytes(value: BytesLike) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    raise TypeError("Expected str or bytes.")


def _key_bytes(key: BytesLike) -> bytes:
    data = _to_bytes(key)
    if len(data) < MIN_KEY_BYTES:
        # Peppers and signing keys are 64 random characters (task 1.3).
        raise ValueError("HMAC key is too short.")
    return data


def hmac_sha256_hex(key: BytesLike, message: BytesLike) -> str:
    """Hex HMAC-SHA256 of ``message`` under ``key`` (at least 32 bytes)."""
    return hmac.new(_key_bytes(key), _to_bytes(message), hashlib.sha256).hexdigest()


def mobile_hash(pepper: BytesLike, mobile_e164: str) -> str:
    """Keyed hash of a normalised (E.164) mobile number, for use as a key."""
    if not mobile_e164 or not mobile_e164.startswith("+"):
        raise ValueError("Mobile number must be normalised to E.164 first.")
    return hmac_sha256_hex(pepper, mobile_e164)


def token_hash(token: str) -> str:
    """SHA-256 hex of a high-entropy opaque token (refresh tokens)."""
    if not token:
        raise ValueError("token is required.")
    return hashlib.sha256(_to_bytes(token)).hexdigest()


def constant_time_equals(a: BytesLike, b: BytesLike) -> bool:
    """Timing-safe equality for hashes, signatures and tokens."""
    return hmac.compare_digest(_to_bytes(a), _to_bytes(b))


def generate_token(nbytes: int = 32) -> str:
    """URL-safe random token with ``nbytes`` of entropy (default 256 bits)."""
    if nbytes < 16:
        raise ValueError("Tokens need at least 128 bits of entropy.")
    return secrets.token_urlsafe(nbytes)


def new_uuid() -> str:
    """Random UUID v4 string (lower case)."""
    return str(uuid.uuid4())
