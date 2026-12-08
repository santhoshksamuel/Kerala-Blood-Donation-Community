"""Backend role checks (design 7.3; Req 1.2, 1.5, 1.6, 3.7).

The API Gateway authorizer (task 4.1) proves the token is genuine. This
module then checks, on every protected request, against the stored account:

1. the authorizer context is present (``user_id``, ``role``, ``tv``);
2. the account exists and ``account_status == "active"``;
3. the token's ``tv`` equals the stored ``token_version``, so logout,
   suspension, deactivation and role changes take effect immediately;
4. the token's role equals the stored role, and the stored role is one of
   the roles allowed for the route.

Failures: 1-3 -> 401 ``UNAUTHENTICATED``; 4 -> 403 ``FORBIDDEN``. A denied
call to an ``/admin`` route is also written to the audit log as
``ACCESS_DENIED`` (Req 1.5).

Identity comes only from ``requestContext.authorizer``, which API Gateway
sets after running the authorizer. Role, user or donor IDs in the body,
query string or headers are never used for authorisation (Req 1.6).

Usage::

    @api_handler
    @require_role("admin", "super_admin")
    def handler(event, context, caller):
        ...
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from utils.errors import Forbidden, Unauthenticated
from utils.logging import get_logger

_log = get_logger("rbac")

ROLES = ("donor", "admin", "super_admin")


@dataclass(frozen=True)
class Caller:
    user_id: str
    role: str
    account: Mapping[str, Any]


def _authorizer_context(event: Mapping[str, Any]) -> Mapping[str, Any]:
    context = (event.get("requestContext") or {}).get("authorizer") or {}
    return context if isinstance(context, Mapping) else {}


def _int(value: Any) -> Optional[int]:
    # REST API authorizer context values arrive as strings.
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _route(event: Mapping[str, Any]) -> str:
    return str(event.get("resource") or event.get("path") or "")


def _audit_denied(event: Mapping[str, Any], actor_id: str, actor_role: str, reason: str) -> None:
    if not _route(event).startswith("/admin"):
        return
    try:
        from services import audit_service

        audit_service.record(
            actor_id=actor_id or "unknown",
            actor_role=actor_role if actor_role in ("donor", "admin", "super_admin") else "anonymous",
            action="ACCESS_DENIED",
            category="security",
            target_type="ROUTE",
            target_id=f"{event.get('httpMethod', '?')}:{_route(event)}",
            outcome="denied",
            details={"reason": reason},
        )
    except Exception as exc:  # noqa: BLE001 - never turn a 403 into a 500
        _log.error("access_denied_audit_failed", extra={"error_type": type(exc).__name__})


def authenticate(event: Mapping[str, Any], *allowed_roles: str) -> Caller:
    """Return the verified caller or raise ``Unauthenticated`` / ``Forbidden``."""
    if not allowed_roles or any(r not in ROLES for r in allowed_roles):
        raise ValueError("allowed_roles must be a non-empty subset of the known roles.")
    from repositories import users_repository

    ctx = _authorizer_context(event)
    user_id = ctx.get("user_id")
    token_role = ctx.get("role")
    token_version = _int(ctx.get("tv"))
    if not isinstance(user_id, str) or not user_id or token_role not in ROLES or token_version is None:
        _log.info("rbac_denied", extra={"reason": "missing_context"})
        raise Unauthenticated()

    account = users_repository.get_user(user_id)
    if not account or account.get("account_status") != "active":
        _log.info("rbac_denied", extra={"reason": "account_inactive"})
        _audit_denied(event, user_id, token_role, "account_inactive")
        raise Unauthenticated()
    if int(account.get("token_version", 0)) != token_version:
        _log.info("rbac_denied", extra={"reason": "stale_token"})
        _audit_denied(event, user_id, token_role, "stale_token")
        raise Unauthenticated()

    stored_role = account.get("role")
    if stored_role != token_role or stored_role not in allowed_roles:
        _log.info("rbac_denied", extra={"reason": "role_not_allowed", "role": stored_role})
        _audit_denied(event, user_id, str(stored_role), "role_not_allowed")
        raise Forbidden()
    return Caller(user_id=user_id, role=stored_role, account=account)


def require_role(*allowed_roles: str) -> Callable:
    """Decorator: call ``handler(event, context, caller)`` only for an allowed, active caller."""
    if not allowed_roles or any(r not in ROLES for r in allowed_roles):
        raise ValueError("allowed_roles must be a non-empty subset of the known roles.")

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(event: Mapping[str, Any], context: Any) -> Any:
            caller = authenticate(event, *allowed_roles)
            return func(event, context, caller)

        return wrapper

    return decorator

