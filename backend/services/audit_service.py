"""Audit event recording (design 5.3 T8; Req 19.1-19.4, 19.6, 11.2).

``record`` writes one event and raises if the write fails, so callers that
must fail closed (contact disclosure, A-16) can rely on it. ``record_op``
returns the same event as a transaction operation, so a change and its audit
event can be written atomically.

Event fields: audit ID, actor (user ID or seeker session ID) and role,
action, category, target (``<TYPE>#<id>``), UTC timestamp, IST day, outcome,
request ID, sanitised ``details``, and ``source_ip`` only when the platform
setting ``audit_store_source_ip`` is on (default off, AD-013).

``details`` is sanitised before storage:

- contact data is removed entirely: mobile/phone numbers, addresses, full
  names, coordinates;
- secrets are removed: OTPs, tokens, authorization headers, peppers, keys;
- any mobile number left inside text is masked;
- the serialised size is capped.

Disclosed donors are referenced by donor ID only (Req 19.3).
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Mapping, Optional

from repositories import audit_repository
from utils import config
from utils.crypto import new_uuid
from utils.dates import ist_date, now_utc, utc_timestamp
from utils.logging import current_request_id, sanitise

MAX_DETAILS_BYTES = 8 * 1024

# Removed from details on top of the logging deny-list (utils.logging).
_AUDIT_DENY_KEYS = frozenset({
    "mobile", "phone", "mobile_number", "phone_number", "mobile_e164",
    "address", "full_name", "residence_coords", "coords", "lat", "lng", "latitude", "longitude",
    "otp", "otp_hash", "pepper", "secret", "password",
    "pin", "pin_hash", "pin_salt", "new_pin", "current_pin", "password_hash", "salt", "hash",
})
_TARGET_TYPE_RE = re.compile(r"^[A-Z_]{2,20}$")
# "seeker" stays readable for events written before Change 001.
ACTOR_ROLES = ("donor", "admin", "super_admin", "seeker", "system", "anonymous")


def _strip(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "[TRUNCATED]"
    if isinstance(value, Mapping):
        return {
            str(k): _strip(v, depth + 1)
            for k, v in value.items()
            if str(k).strip().lower().replace("-", "_") not in _AUDIT_DENY_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_strip(v, depth + 1) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_strip(v, depth + 1) for v in value)
    return value


def sanitise_details(details: Optional[Mapping[str, Any]]) -> dict:
    """Remove contact data and secrets from ``details`` and cap its size."""
    if not details:
        return {}
    cleaned = sanitise(_strip(details))  # logging deny-list + mobile masking
    encoded = json.dumps(cleaned, default=str, ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_DETAILS_BYTES:
        return {"truncated": True, "keys": sorted(cleaned)[:50]}
    return cleaned


def build_event(
    *,
    actor_id: str,
    actor_role: str,
    action: str,
    category: str,
    target_type: str,
    target_id: str,
    outcome: str = "success",
    details: Optional[Mapping[str, Any]] = None,
    request_id: Optional[str] = None,
    source_ip: Optional[str] = None,
    now: Optional[datetime] = None,
) -> dict:
    """Build a validated, sanitised audit event (not yet written)."""
    if actor_role not in ACTOR_ROLES:
        raise ValueError("Unknown actor role.")
    if not actor_id or not action or not target_id:
        raise ValueError("actor_id, action and target_id are required.")
    if not _TARGET_TYPE_RE.match(target_type or ""):
        raise ValueError("target_type must be upper-case letters, e.g. DONOR.")
    moment = now or now_utc()
    timestamp = utc_timestamp(moment)
    audit_id = new_uuid()
    event = {
        "target": f"{target_type}#{target_id}",
        "event_sk": f"{timestamp}#{audit_id}",
        "audit_id": audit_id,
        "timestamp": timestamp,
        "day": ist_date(moment).isoformat(),
        "actor_id": str(actor_id),
        "actor_role": actor_role,
        "action": str(action).upper(),
        "category": category,
        "outcome": outcome,
        "request_id": request_id or current_request_id() or "none",
        "details": sanitise_details(details),
    }
    if source_ip and config.get_settings().get("audit_store_source_ip"):
        event["source_ip"] = str(source_ip)[:64]
    return event


def record(**kwargs: Any) -> dict:
    """Write one audit event. Raises if it cannot be written (callers fail closed)."""
    event = build_event(**kwargs)
    audit_repository.append(event)
    return event


def record_op(**kwargs: Any) -> dict:
    """Audit event as a transaction operation (write it together with the change)."""
    return audit_repository.append_op(build_event(**kwargs))


# =============================================================================
# Audit queries (task 13.2; design 9.2; Req 17.5, 19.5). Route in task 11.x.
# =============================================================================
#
# ``query_events(account, params)`` with exactly one of ``target``
# (``<TYPE>#<id>``), ``day`` (IST ``YYYY-MM-DD``) or ``actor``, plus optional
# ``category``, ``limit`` (1-100, default 50) and ``page_token``.
#
# Role scope: administrators see every category except ``admin_mgmt`` and
# ``settings``; asking for one of those is ``Forbidden`` (403). Without a
# category the query is filtered to the allowed ones, so hidden events never
# leave DynamoDB. Super administrators see all categories.
#
# Paging: ``next_page_token`` is ``<payload>.<signature>``. The payload holds
# the DynamoDB position, a fingerprint of the query, the requesting user and
# an expiry (1 hour); the signature is HMAC-SHA256 with the
# ``kbdc/<env>/page-token-key`` secret (env ``SECRET_PAGE_TOKEN_KEY``, JSON
# ``{"key": ...}``). A token from another user, another query, an old token or
# a modified one is rejected. Because DynamoDB applies the limit before the
# category filter, a page can hold fewer events than ``limit`` while more
# follow; clients should follow ``next_page_token`` until it is ``null``.

import base64  # noqa: E402
import hashlib  # noqa: E402
import time  # noqa: E402
from decimal import Decimal  # noqa: E402
from typing import Dict, List, Tuple  # noqa: E402

from utils import validation as v  # noqa: E402
from utils.crypto import constant_time_equals, hmac_sha256_hex  # noqa: E402
from utils.errors import Forbidden, ValidationError  # noqa: E402

PAGE_TOKEN_ENV = "SECRET_PAGE_TOKEN_KEY"
PAGE_TOKEN_TTL_SECONDS = 3600
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
STAFF_ROLES = ("admin", "super_admin")
ADMIN_HIDDEN_CATEGORIES = ("admin_mgmt", "settings")
EVENT_FIELDS = ("audit_id", "timestamp", "actor_id", "actor_role", "action", "category", "target", "outcome", "details")
PAGE_TOKEN_MESSAGE = "This page link is no longer valid. Please run the search again."

QUERY_SCHEMA = {
    "target": v.Field(v.string(3, 160, pattern=r"[A-Z_]{2,20}#[A-Za-z0-9_.:-]{1,128}",
                               message="Use the form TYPE#id, for example DONOR#<id>."), required=False),
    "day": v.Field(v.iso_date(), required=False),
    "actor": v.Field(v.string(1, 128, pattern=r"[A-Za-z0-9_.:-]{1,128}", message="Enter a valid actor ID."), required=False),
    "category": v.Field(v.enum(audit_repository.CATEGORIES), required=False),
    "limit": v.Field(v.string(1, 3, pattern=r"[0-9]{1,3}", message="Enter a number from 1 to 100."), required=False),
    "page_token": v.Field(v.string(10, 4096), required=False),
}


def allowed_categories(role: str) -> Optional[List[str]]:
    """Categories ``role`` may read; ``None`` means all (super administrator)."""
    if role == "super_admin":
        return None
    if role == "admin":
        return [c for c in audit_repository.CATEGORIES if c not in ADMIN_HIDDEN_CATEGORIES]
    raise Forbidden()


def _token_key() -> str:
    return config.get_secret_json(PAGE_TOKEN_ENV)["key"]


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _plain(value: Any) -> Any:
    """DynamoDB Decimal -> int/float so the position can be serialised."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, Mapping):
        return {k: _plain(x) for k, x in value.items()}
    return value


def sign_page_token(position: Mapping[str, Any], *, fingerprint: str, user_id: str, now: Optional[int] = None) -> str:
    issued = int(time.time()) if now is None else int(now)
    payload = json.dumps({"k": _plain(dict(position)), "f": fingerprint, "u": user_id,
                          "e": issued + PAGE_TOKEN_TTL_SECONDS}, separators=(",", ":"), sort_keys=True)
    body = _b64(payload.encode("utf-8"))
    return f"{body}.{hmac_sha256_hex(_token_key(), body)}"


def read_page_token(token: str, *, fingerprint: str, user_id: str, now: Optional[int] = None) -> dict:
    """The DynamoDB position in a valid token, or ``ValidationError``."""
    current = int(time.time()) if now is None else int(now)
    try:
        body, signature = token.split(".", 1)
        if not constant_time_equals(hmac_sha256_hex(_token_key(), body), signature):
            raise ValueError("bad signature")
        payload = json.loads(_unb64(body).decode("utf-8"))
        if payload.get("f") != fingerprint or payload.get("u") != user_id or int(payload.get("e", 0)) < current:
            raise ValueError("wrong query, user or expired")
        position = payload["k"]
        if not isinstance(position, dict) or not position:
            raise ValueError("bad position")
        return position
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise ValidationError(PAGE_TOKEN_MESSAGE, fields={"page_token": PAGE_TOKEN_MESSAGE}) from None


def _event_view(item: Mapping[str, Any]) -> dict:
    return {k: item.get(k) for k in EVENT_FIELDS}


def query_events(account: Mapping[str, Any], params: Mapping[str, Any], *, now: Optional[int] = None) -> dict:
    """``GET /admin/audit``. Returns ``{"events": [...], "next_page_token": str | None}``."""
    role = account.get("role")
    if role not in STAFF_ROLES:
        raise Forbidden()
    data = v.validate(dict(params or {}), QUERY_SCHEMA)
    modes = [m for m in ("target", "day", "actor") if data.get(m) is not None]
    if len(modes) != 1:
        raise ValidationError("Choose exactly one of target, day or actor.",
                              fields={m: "Choose exactly one of target, day or actor." for m in (modes or ["target"])})
    mode = modes[0]
    value = data[mode].isoformat() if mode == "day" else data[mode]
    limit = int(data.get("limit") or DEFAULT_LIMIT)
    if not 1 <= limit <= MAX_LIMIT:
        raise ValidationError(fields={"limit": "Enter a number from 1 to 100."})

    allowed = allowed_categories(role)
    requested = data.get("category")
    if requested is not None:
        if allowed is not None and requested not in allowed:
            raise Forbidden("You do not have access to this audit category.")
        categories: Optional[List[str]] = [requested]
    else:
        categories = allowed  # None for super administrators = no filter

    fingerprint = hashlib.sha256("|".join([mode, value, requested or "", role, str(limit)]).encode("utf-8")).hexdigest()
    start_key = None
    if data.get("page_token"):
        start_key = read_page_token(data["page_token"], fingerprint=fingerprint, user_id=account["user_id"], now=now)

    query = {"target": audit_repository.query_by_target, "day": audit_repository.query_by_day,
             "actor": audit_repository.query_by_actor}[mode]
    items, last_key = query(value, categories=categories, limit=limit, start_key=start_key)
    next_token = (sign_page_token(last_key, fingerprint=fingerprint, user_id=account["user_id"], now=now)
                  if last_key else None)
    return {"events": [_event_view(i) for i in items], "next_page_token": next_token}

