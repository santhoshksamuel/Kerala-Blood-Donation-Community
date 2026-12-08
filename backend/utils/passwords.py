"""Administrator password hashing (Change 001; design 14.4; Req 3 Change 001 block 4-6).

The administrator password is stored only in the ``kbdc/<env>/admin-credentials``
secret, as ``PBKDF2-HMAC-SHA256(password, 16-byte random salt, ITERATIONS)``.
The plain password never reaches a file, a log, an audit event, an
environment variable or the database. ``scripts/set_admin_password.py``
writes the secret; ``auth_service.admin_login`` checks it.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from typing import Any, Mapping

from utils.crypto import constant_time_equals

ITERATIONS = 600_000
SALT_BYTES = 16
MIN_LENGTH = 8
MAX_LENGTH = 128


def check_strength(password: Any) -> None:
    """Raise ``ValueError`` with a user-facing message if the password is not acceptable."""
    if not isinstance(password, str) or not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        raise ValueError(f"The password must be {MIN_LENGTH} to {MAX_LENGTH} characters long.")
    if password.strip() != password:
        raise ValueError("The password must not start or end with a space.")


def _derive(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def hash_password(password: str, *, iterations: int = ITERATIONS) -> dict:
    """``{"salt", "hash", "iterations"}`` to store in the admin-credentials secret."""
    check_strength(password)
    salt = secrets.token_bytes(SALT_BYTES)
    return {
        "salt": base64.b64encode(salt).decode("ascii"),
        "hash": base64.b64encode(_derive(password, salt, iterations)).decode("ascii"),
        "iterations": int(iterations),
    }


def verify_password(password: Any, stored: Mapping[str, Any]) -> bool:
    """True if ``password`` matches ``stored``. Always does the full PBKDF2 work."""
    try:
        salt = base64.b64decode(stored["salt"])
        expected = base64.b64decode(stored["hash"])
        iterations = int(stored["iterations"])
    except (KeyError, TypeError, ValueError):
        salt, expected, iterations = b"kbdc-no-salt-set", b"", ITERATIONS
    candidate = password if isinstance(password, str) and len(password) <= MAX_LENGTH else ""
    derived = _derive(candidate, salt, max(1, iterations))
    return bool(expected) and constant_time_equals(derived, expected)
