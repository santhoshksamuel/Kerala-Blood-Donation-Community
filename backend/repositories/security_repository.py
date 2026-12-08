"""Refresh tokens and rate-limit counters: table T5 ``security``
(design 5.3, 7.4; AP-13, AP-14). OTP challenges and seeker sessions were
removed by Change 001 (design 14.1); old items of those types expire by TTL.

All times are Unix epoch seconds passed in by the caller (``now``), so the
logic is deterministic and testable. Every item carries ``ttl`` for DynamoDB
expiry, but expiry is always enforced in code via ``expires_at`` because TTL
deletion can lag by up to about 48 hours.

Item types (``pk``):

``REFRESH#<sha256(token)>``
    Refresh token record. Rotation marks the old record ``rotated`` (kept
    until expiry) so reuse of a rotated token can be detected (design 7.4).

``RL#<scope>#<subject>#<window_start>``
    Fixed-window counter. ``subject`` must already be a hash (mobile hash or
    hashed IP); raw phone numbers and IPs are never stored here.
"""

from __future__ import annotations

import re
from typing import Optional, Tuple

from repositories import base

TABLE = "security"
TTL_GRACE_SECONDS = 24 * 3600

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_PART = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _require_hash(value: str, name: str) -> None:
    if not isinstance(value, str) or not _HEX64.match(value):
        raise ValueError(f"{name} must be a 64-character lower-case hex hash.")


def _require_part(value: str, name: str) -> None:
    if not isinstance(value, str) or not _SAFE_PART.match(value):
        raise ValueError(f"{name} contains unsupported characters.")


def _require_epoch(value: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer epoch time.")


# =============================================================================
# Refresh tokens
# =============================================================================

def refresh_pk(token_hash: str) -> str:
    _require_hash(token_hash, "token_hash")
    return f"REFRESH#{token_hash}"


def new_refresh_item(token_hash: str, *, user_id: str, role: str, token_version: int, issued_at: int, expires_at: int) -> dict:
    _require_epoch(issued_at, "issued_at")
    _require_epoch(expires_at, "expires_at")
    return {
        "pk": refresh_pk(token_hash),
        "user_id": user_id,
        "role": role,
        "token_version": token_version,
        "status": "active",
        "issued_at": issued_at,
        "expires_at": expires_at,
        "ttl": expires_at + TTL_GRACE_SECONDS,
    }


def put_refresh(item: dict) -> None:
    base.put_item(TABLE, item, condition="attribute_not_exists(pk)")


def get_refresh(token_hash: str) -> Optional[dict]:
    return base.get_item(TABLE, {"pk": refresh_pk(token_hash)}, consistent=True)


def rotate_refresh(old_hash: str, new_item: dict, *, now: int) -> bool:
    """Mark the old token ``rotated`` and store the new one, atomically.

    Returns ``False`` if the old token is not active or has expired (for
    example a concurrent refresh already rotated it).
    """
    _require_epoch(now, "now")
    try:
        base.transact_write([
            base.update_op(
                TABLE,
                {"pk": refresh_pk(old_hash)},
                "SET #status = :rotated, rotated_at = :now",
                condition="#status = :active AND expires_at > :now",
                names={"#status": "status"},
                values={":rotated": "rotated", ":active": "active", ":now": now},
            ),
            base.put_op(TABLE, new_item, condition="attribute_not_exists(pk)"),
        ])
        return True
    except base.ConditionFailed:
        return False


def delete_refresh(token_hash: str) -> None:
    base.delete_item(TABLE, {"pk": refresh_pk(token_hash)})


# =============================================================================
# Rate limits
# =============================================================================

def get_counter(scope: str, subject: str, *, window_seconds: int, now: int) -> int:
    """Current count in the window containing ``now`` (0 if none)."""
    _require_part(scope, "scope")
    _require_part(subject, "subject")
    _require_epoch(now, "now")
    window_start = now - (now % window_seconds)
    item = base.get_item(TABLE, {"pk": f"RL#{scope}#{subject}#{window_start}"}, consistent=True)
    return int(item.get("count", 0)) if item else 0


def increment_counter(
    scope: str,
    subject: str,
    *,
    window_seconds: int,
    limit: int,
    now: int,
    amount: int = 1,
) -> Tuple[bool, int]:
    """Count ``amount`` events in a fixed window.

    Returns ``(True, count_after)`` if allowed, or ``(False, retry_after_seconds)``
    if adding ``amount`` would exceed ``limit``. The counter never exceeds
    ``limit``: DynamoDB conditions cannot add, so the check is
    ``count <= limit - amount``.
    """
    _require_part(scope, "scope")
    _require_part(subject, "subject")
    _require_epoch(now, "now")
    if window_seconds <= 0 or limit <= 0:
        raise ValueError("window_seconds and limit must be positive.")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount < 1:
        raise ValueError("amount must be a positive integer.")
    window_start = now - (now % window_seconds)
    window_end = window_start + window_seconds
    if amount > limit:
        return False, max(1, window_end - now)
    try:
        item = base.update_item(
            TABLE,
            {"pk": f"RL#{scope}#{subject}#{window_start}"},
            "ADD #count :amount SET #ttl = if_not_exists(#ttl, :ttl)",
            condition="attribute_not_exists(#count) OR #count <= :max_before",
            names={"#count": "count", "#ttl": "ttl"},
            values={":amount": amount, ":max_before": limit - amount, ":ttl": window_end + 3600},
        )
        return True, int(item["count"])
    except base.ConditionFailed:
        return False, max(1, window_end - now)
