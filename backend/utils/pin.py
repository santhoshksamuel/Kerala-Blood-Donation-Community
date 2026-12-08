"""Donor PINs (Change 001; design 14.3; Req 2.10, Req 3 C001).

A donor opens their own record with mobile number + PIN. Only a slow,
salted, peppered hash of the PIN is stored:

    PBKDF2-HMAC-SHA256(password = PIN, salt = random 16 bytes || pepper,
                       iterations = ITERATIONS)

- The salt is per record and stored with the hash (base64).
- The pepper is the ``kbdc/<env>/mobile-pepper`` secret, so the table alone
  is not enough to guess PINs offline.
- The iteration count is stored per record so it can be raised later
  without breaking existing PINs.
- Comparison is constant-time. ``dummy_verify`` does the same work for an
  unknown number, so response time does not reveal whether a number is
  registered.

The PIN itself is never stored, logged, returned or put in an exception.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from typing import Any, Mapping, Optional

from utils.crypto import constant_time_equals
from utils.validation import FieldError

ITERATIONS = 210_000
SALT_BYTES = 16
MIN_LENGTH = 4
MAX_LENGTH = 6

FORMAT_MESSAGE = "Enter a PIN of 4 to 6 digits."
WEAK_MESSAGE = "This PIN is too easy to guess. Do not use repeated digits or 1234."

_SEQUENCES = {"1234", "12345", "123456", "4321", "54321", "654321"}

# Fixed salt and hash used only to spend the same time on unknown numbers.
_DUMMY_SALT = b"kbdc-dummy-salt!"


def validate_pin(value: Any) -> str:
    """Return the PIN if it is 4-6 digits and not trivially weak; raise ``FieldError`` otherwise."""
    if not isinstance(value, str) or not value.isascii() or not value.isdigit():
        raise FieldError(FORMAT_MESSAGE)
    if not MIN_LENGTH <= len(value) <= MAX_LENGTH:
        raise FieldError(FORMAT_MESSAGE)
    if len(set(value)) == 1 or value in _SEQUENCES:
        raise FieldError(WEAK_MESSAGE)
    return value


def pin_field():
    """Validator for schemas (``v.Field(pin.pin_field())``)."""
    return validate_pin


def _derive(pin: str, salt: bytes, pepper: str, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("ascii"), salt + pepper.encode("utf-8"), iterations)


def hash_pin(pin: str, pepper: str, *, iterations: Optional[int] = None) -> dict:
    """Fields to store on the account item: ``pin_hash``, ``pin_salt``, ``pin_iterations``."""
    validate_pin(pin)
    rounds = int(iterations or ITERATIONS)
    salt = secrets.token_bytes(SALT_BYTES)
    digest = _derive(pin, salt, pepper, rounds)
    return {
        "pin_hash": base64.b64encode(digest).decode("ascii"),
        "pin_salt": base64.b64encode(salt).decode("ascii"),
        "pin_iterations": rounds,
    }


def verify_pin(pin: Any, record: Mapping[str, Any], pepper: str) -> bool:
    """True if ``pin`` matches the hash stored on ``record`` (an account item)."""
    stored, salt_b64 = record.get("pin_hash"), record.get("pin_salt")
    try:
        rounds = int(record.get("pin_iterations") or 0)
    except (TypeError, ValueError):
        rounds = 0
    if not isinstance(pin, str) or not pin.isascii() or not stored or not salt_b64 or rounds <= 0:
        dummy_verify(pin if isinstance(pin, str) else "", pepper)
        return False
    try:
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(stored)
    except (ValueError, TypeError):
        return False
    return constant_time_equals(_derive(pin, salt, pepper, rounds), expected)


def dummy_verify(pin: str, pepper: str) -> None:
    """Spend the same PBKDF2 work as a real check (unknown number, no PIN set)."""
    safe = pin if isinstance(pin, str) and pin.isascii() else ""
    _derive(safe, _DUMMY_SALT, pepper, ITERATIONS)
