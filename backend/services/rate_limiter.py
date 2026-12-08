"""Application-level rate limits (design 14.3, 14.4; Req 2.11, Req 3 Change 001 block).

Fixed-window counters in the security table. The values are code constants,
not platform settings (design 14.6). The WhatsApp OTP and contact-reveal
limits were removed by Change 001.

==========================  ==============================  ===============
Scope                       Subject                         Window / limit
==========================  ==============================  ===============
``register_ip_hour``        hashed source IP                1 h / 10 registrations
``pin_ip_hour``             hashed source IP                1 h / 30 PIN attempts
``pin_fail``                mobile hash                     15 min / 5 wrong PINs, then locked
``admin_ip_hour``           hashed source IP                1 h / 20 admin sign-in attempts
``admin_fail``              ``admin`` (one account)         15 min / 5 wrong passwords, then locked
==========================  ==============================  ===============

The admin lockout is global, so anyone can pause admin sign-in for up to 15
minutes by sending wrong passwords (accepted for dev, design 14.4).

Registration attempts are counted before validation, so invalid attempts
use up the allowance too. The PIN lockout uses a fixed 15-minute window: a
lock lasts until that window ends (at most 15 minutes).

Source IPs are never stored: the subject is ``HMAC-SHA256(mobile_pepper, "ip:" + ip)``.
A plain hash would be reversible for IPv4, which has only 2^32 values.

These limits work alongside API Gateway throttling and AWS WAF per-IP rules
(design 8.2, 8.6, 14.7).
"""

from __future__ import annotations

from typing import Optional

from repositories import security_repository as security
from utils import config
from utils.crypto import hmac_sha256_hex
from utils.errors import RateLimited
from utils.logging import emit_metric, get_logger

_log = get_logger("rate_limiter")

HOUR = 3600
PEPPER_ENV = "SECRET_MOBILE_PEPPER"

REGISTER_PER_IP_HOUR = 10
PIN_PER_IP_HOUR = 30
PIN_FAIL_WINDOW = 15 * 60
PIN_FAIL_LIMIT = 5
_FAIL_COUNTER_CAP = 1_000_000  # failures are always counted; the lockout check reads the count
ADMIN_PER_IP_HOUR = 20
ADMIN_FAIL_WINDOW = 15 * 60
ADMIN_FAIL_LIMIT = 5
ADMIN_SUBJECT = "admin"  # one administrator account: the lockout is global (design 14.4)
MESSAGE_REGISTER = "Too many registrations from this connection. Please try again later."
MESSAGE_ADMIN_LOCKED = "Too many wrong sign-in attempts. Admin sign-in is paused for 15 minutes."
MESSAGE_PIN_IP = "Too many attempts from this connection. Please try again later."
MESSAGE_PIN_LOCKED = "Too many wrong PINs for this number. Try again in 15 minutes."


def ip_subject(source_ip: Optional[str], *, pepper: Optional[str] = None) -> str:
    """Keyed hash of the source IP (``"unknown"`` if API Gateway gave none)."""
    key = pepper if pepper is not None else config.get_secret_json(PEPPER_ENV)["pepper"]
    return hmac_sha256_hex(key, "ip:" + (source_ip or "unknown").strip())


def _consume(scope: str, subject: str, window: int, limit: int, now: int, message: str, amount: int = 1) -> int:
    allowed, value = security.increment_counter(
        scope, subject, window_seconds=window, limit=limit, now=now, amount=amount
    )
    if not allowed:
        _log.info("rate_limited", extra={"scope": scope})
        emit_metric("RateLimited", dimensions={"Scope": scope.split("_")[0]})
        raise RateLimited(message, retry_after_seconds=value)
    return value


def _locked(scope: str, subject: str, *, window: int, limit: int, now: int, message: str, metric_scope: str) -> None:
    """Raise ``RateLimited`` if ``subject`` has ``limit`` or more failures in the current window."""
    failures = security.get_counter(scope, subject, window_seconds=window, now=now)
    if failures >= limit:
        window_end = now - (now % window) + window
        _log.info("rate_limited", extra={"scope": scope})
        emit_metric("RateLimited", dimensions={"Scope": metric_scope})
        raise RateLimited(message, retry_after_seconds=max(1, window_end - now))


def _count_failure(scope: str, subject: str, *, window: int, now: int) -> int:
    _, count = security.increment_counter(scope, subject, window_seconds=window, limit=_FAIL_COUNTER_CAP, now=now)
    return count


def check_register(source_ip: Optional[str], *, now: int) -> None:
    """Per-IP limit on public donor registration (Req 2.11)."""
    _consume("register_ip_hour", ip_subject(source_ip), HOUR, REGISTER_PER_IP_HOUR, now, MESSAGE_REGISTER)


def check_pin_attempt(mobile_hash: str, source_ip: Optional[str], *, now: int) -> None:
    """Before checking a PIN: per-IP limit, then the per-number lockout."""
    _consume("pin_ip_hour", ip_subject(source_ip), HOUR, PIN_PER_IP_HOUR, now, MESSAGE_PIN_IP)
    _locked("pin_fail", mobile_hash, window=PIN_FAIL_WINDOW, limit=PIN_FAIL_LIMIT, now=now,
            message=MESSAGE_PIN_LOCKED, metric_scope="pin")


def record_pin_failure(mobile_hash: str, *, now: int) -> int:
    """Count one wrong PIN for the number. Returns the failures in the current window."""
    return _count_failure("pin_fail", mobile_hash, window=PIN_FAIL_WINDOW, now=now)


def check_admin_attempt(source_ip: Optional[str], *, now: int) -> None:
    """Before checking the admin password: per-IP limit, then the global admin lockout."""
    _consume("admin_ip_hour", ip_subject(source_ip), HOUR, ADMIN_PER_IP_HOUR, now, MESSAGE_PIN_IP)
    _locked("admin_fail", ADMIN_SUBJECT, window=ADMIN_FAIL_WINDOW, limit=ADMIN_FAIL_LIMIT, now=now,
            message=MESSAGE_ADMIN_LOCKED, metric_scope="admin")


def record_admin_failure(*, now: int) -> int:
    """Count one wrong administrator sign-in. Returns the failures in the current window."""
    return _count_failure("admin_fail", ADMIN_SUBJECT, window=ADMIN_FAIL_WINDOW, now=now)
