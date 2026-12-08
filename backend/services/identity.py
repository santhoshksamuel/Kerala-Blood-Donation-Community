"""Mobile-number identity helpers (Change 001).

``mobile_hash_for`` was in ``otp_service``; it lives here now because OTPs
are removed. The mobile hash (HMAC with the ``kbdc/<env>/mobile-pepper``
secret) is the DynamoDB key for accounts, so this pepper must never change.
The same pepper also peppers donor PIN hashes (``utils.pin``).
"""

from __future__ import annotations

from utils import config
from utils.crypto import mobile_hash as _mobile_hash
from utils.errors import ValidationError
from utils.validation import FieldError, normalise_mobile

MOBILE_PEPPER_ENV = "SECRET_MOBILE_PEPPER"


def mobile_pepper() -> str:
    return config.get_secret_json(MOBILE_PEPPER_ENV)["pepper"]


def mobile_hash_for(mobile_e164: str) -> str:
    """Keyed hash of a normalised (E.164) mobile number."""
    return _mobile_hash(mobile_pepper(), mobile_e164)


def normalise(mobile: object, field: str = "mobile") -> str:
    """E.164 number, or ``ValidationError`` on ``field``."""
    try:
        return normalise_mobile(mobile)
    except FieldError as exc:
        raise ValidationError(fields={field: exc.message}) from None
