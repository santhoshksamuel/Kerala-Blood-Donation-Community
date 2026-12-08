"""Sign-in and token issue (design 7.1, 14.3, 14.4; Req 3 and its Change 001 block).

``pin_login``     - donor signs in with mobile number + PIN (lockout, generic errors).
``admin_login``   - the administrator signs in with username + password.
``issue_tokens``  - access JWT + opaque refresh token (stored hashed).
``refresh`` / ``logout`` - rotation and revocation (design 7.4).

Accounts are created by public registration (``donor_service.register_public``);
the WhatsApp OTP login was removed by Change 001.

Token lifetimes (design 7.1, proposed values):

==============  ===============  ================
Role            Access token     Refresh token
==============  ===============  ================
donor           15 minutes       7 days
admin, super    10 minutes       8 hours
==============  ===============  ================

Access tokens carry ``sub``, ``role`` and ``tv`` (token version) and are
accepted by the user authorizer (task 4.1): issuer ``kbdc-<env>``, audience
``kbdc-api``, type ``access``.

Suspended or deactivated accounts cannot sign in.
"""

from __future__ import annotations

from typing import Optional

from repositories import donors_repository, security_repository as security, users_repository as users
from services import audit_service
from utils import config, jwt
from utils.crypto import generate_token, token_hash
from utils.errors import Unauthenticated
from utils.logging import get_logger

_log = get_logger("auth_service")

JWT_KEYS_ENV = "SECRET_JWT_KEYS"
AUDIENCE = "kbdc-api"
TOKEN_TYPE = "access"

ACCESS_TTL = {"donor": 15 * 60, "admin": 10 * 60, "super_admin": 10 * 60}
REFRESH_TTL = {"donor": 7 * 24 * 3600, "admin": 8 * 3600, "super_admin": 8 * 3600}

INACTIVE_MESSAGE = "This account cannot sign in. Please contact support."


def issuer() -> str:
    return f"kbdc-{config.env_name()}"


def signing_keys() -> jwt.SigningKeys:
    return jwt.SigningKeys.from_secret(config.get_secret_json(JWT_KEYS_ENV))


def _make_tokens(account: dict, *, now: int) -> tuple:
    """Build (response, refresh_item) without storing anything."""
    role = account["role"]
    access_ttl, refresh_ttl = ACCESS_TTL[role], REFRESH_TTL[role]
    version = int(account.get("token_version", 0))
    access = jwt.issue(
        signing_keys(),
        issuer=issuer(),
        audience=AUDIENCE,
        token_type=TOKEN_TYPE,
        ttl_seconds=access_ttl,
        claims={"sub": account["user_id"], "role": role, "tv": version},
        now=now,
    )
    refresh = generate_token(32)
    item = security.new_refresh_item(
        token_hash(refresh),
        user_id=account["user_id"],
        role=role,
        token_version=version,
        issued_at=now,
        expires_at=now + refresh_ttl,
    )
    return {"access_token": access, "refresh_token": refresh, "expires_in": access_ttl, "role": role}, item


def issue_tokens(account: dict, *, now: int) -> dict:
    """Access JWT + refresh token for an active account. Stores the refresh token hash."""
    response, item = _make_tokens(account, now=now)
    security.put_refresh(item)
    return response


# --- PIN sign-in (Change 001; design 14.3; Req 3 C001 1-3, 7) -----------------

PIN_WRONG_MESSAGE = "Mobile number or PIN is incorrect."


def pin_login(mobile: object, pin: object, source_ip: Optional[str], *, now: int) -> dict:
    """``POST /auth/pin``: open the donor's own record with mobile number + PIN.

    - An unknown number, a staff account or an account without a PIN gets
      the same answer as a wrong PIN, after the same PBKDF2 work.
    - Per-IP limit and a per-number lockout (5 wrong PINs in 15 minutes) are
      checked first; every wrong PIN is counted and audited.
    - Suspended or deactivated accounts are refused after a correct PIN.
    """
    from services import identity, rate_limiter
    from utils import pin as pins

    mobile_e164 = identity.normalise(mobile)
    if not isinstance(pin, str) or not pin:
        from utils.errors import ValidationError

        raise ValidationError(fields={"pin": "Enter your PIN."})
    mobile_hash = identity.mobile_hash_for(mobile_e164)
    rate_limiter.check_pin_attempt(mobile_hash, source_ip, now=now)

    pepper = identity.mobile_pepper()
    account = users.find_user_by_mobile_hash(mobile_hash)
    usable = bool(account) and account.get("role") == "donor" and account.get("pin_hash")
    if usable:
        correct = pins.verify_pin(pin, account, pepper)
    else:
        pins.dummy_verify(pin, pepper)
        correct = False
    if not correct:
        failures = rate_limiter.record_pin_failure(mobile_hash, now=now)
        target = account["user_id"] if account else "unknown"
        audit_service.record(
            actor_id="anonymous", actor_role="anonymous", action="PIN_LOGIN_FAILED", category="security",
            target_type="USER", target_id=target, outcome="denied",
            details={"failures_in_window": failures, "known_number": bool(account)},
        )
        from utils.logging import emit_metric

        emit_metric("PinLoginFailed")
        _log.info("pin_login_failed")
        raise Unauthenticated(PIN_WRONG_MESSAGE)

    if account.get("account_status") != "active":
        audit_service.record(
            actor_id=account["user_id"], actor_role="anonymous", action="LOGIN_REFUSED", category="security",
            target_type="USER", target_id=account["user_id"], outcome="denied",
            details={"reason": account.get("account_status")},
        )
        raise Unauthenticated(INACTIVE_MESSAGE)

    tokens = issue_tokens(account, now=now)
    audit_service.record(
        actor_id=account["user_id"], actor_role=account["role"], action="LOGIN_SUCCEEDED", category="security",
        target_type="USER", target_id=account["user_id"], details={"method": "pin"},
    )
    _log.info("login_succeeded", extra={"role": account["role"], "method": "pin"})
    return {**tokens, "has_donor_profile": donors_repository.get_donor(account["user_id"]) is not None}


# --- Administrator sign-in (Change 001; design 14.4; Req 3 C001 4-7) -----------

ADMIN_CREDENTIALS_ENV = "SECRET_ADMIN_CREDENTIALS"
ADMIN_WRONG_MESSAGE = "Username or password is incorrect."
ADMIN_NOT_SET_UP_MESSAGE = "Admin sign-in is not set up yet."


def admin_login(username: object, password: object, source_ip: Optional[str], *, now: int) -> dict:
    """``POST /auth/admin``: the administrator signs in with username + password.

    - Per-IP limit, then a global lockout after 5 wrong attempts in 15 minutes.
    - The username and the password are both checked on every attempt (the
      PBKDF2 work always runs), and every failure gets the same answer.
    - The account (role ``super_admin``) must exist and be active.
    """
    from services import rate_limiter
    from utils import passwords
    from utils.crypto import constant_time_equals
    from utils.errors import ServiceUnavailable
    from utils.logging import emit_metric

    rate_limiter.check_admin_attempt(source_ip, now=now)
    secret = config.get_secret_json(ADMIN_CREDENTIALS_ENV)
    stored_name, user_id = secret.get("username"), secret.get("user_id")
    if not isinstance(stored_name, str) or not stored_name or not isinstance(user_id, str) or not user_id:
        _log.warning("admin_credentials_not_configured")
        raise ServiceUnavailable(ADMIN_NOT_SET_UP_MESSAGE)

    name_ok = isinstance(username, str) and constant_time_equals(username.strip().lower(), stored_name.lower())
    password_ok = passwords.verify_password(password, secret)
    if not (name_ok and password_ok):
        failures = rate_limiter.record_admin_failure(now=now)
        audit_service.record(
            actor_id="anonymous", actor_role="anonymous", action="ADMIN_LOGIN_FAILED", category="security",
            target_type="USER", target_id=user_id, outcome="denied", details={"failures_in_window": failures},
        )
        emit_metric("AdminLoginFailed")
        _log.info("admin_login_failed")
        raise Unauthenticated(ADMIN_WRONG_MESSAGE)

    account = users.get_user(user_id)
    if not account or account.get("role") != "super_admin" or account.get("account_status") != "active":
        audit_service.record(
            actor_id=user_id, actor_role="anonymous", action="LOGIN_REFUSED", category="security",
            target_type="USER", target_id=user_id, outcome="denied",
            details={"reason": (account or {}).get("account_status") or "account_missing"},
        )
        raise Unauthenticated(INACTIVE_MESSAGE)

    tokens = issue_tokens(account, now=now)
    audit_service.record(
        actor_id=user_id, actor_role="super_admin", action="ADMIN_LOGIN_SUCCEEDED", category="security",
        target_type="USER", target_id=user_id, details={"method": "password"},
    )
    _log.info("login_succeeded", extra={"role": "super_admin", "method": "password"})
    return {**tokens, "has_donor_profile": False}


# --- Refresh and logout (task 4.4; design 7.4; Req 3.6) ----------------------

REFRESH_INVALID_MESSAGE = "Your session has ended. Please sign in again."


def _refresh_hash(refresh_token: object) -> str:
    if not isinstance(refresh_token, str) or not 20 <= len(refresh_token) <= 256:
        raise Unauthenticated(REFRESH_INVALID_MESSAGE)
    return token_hash(refresh_token)


def refresh(refresh_token: str, *, now: int) -> dict:
    """Rotate a refresh token and return new tokens.

    - Unknown, expired or superseded (older token version) tokens are refused.
    - A token that was already rotated is being reused, which suggests it was
      stolen: every token of that user is revoked (token version bumped) and
      the event is audited.
    - The account must still be active.
    """
    current_hash = _refresh_hash(refresh_token)
    item = security.get_refresh(current_hash)
    if not item:
        raise Unauthenticated(REFRESH_INVALID_MESSAGE)
    user_id = item["user_id"]

    if item.get("status") == "rotated":
        users.increment_token_version(user_id)
        audit_service.record(
            actor_id=user_id, actor_role="anonymous", action="REFRESH_TOKEN_REUSED", category="security",
            target_type="USER", target_id=user_id, outcome="denied", details={"action_taken": "all_sessions_revoked"},
        )
        _log.warning("refresh_token_reuse_detected")
        raise Unauthenticated(REFRESH_INVALID_MESSAGE)
    if item.get("status") != "active" or int(item.get("expires_at", 0)) <= now:
        raise Unauthenticated(REFRESH_INVALID_MESSAGE)

    account = users.get_user(user_id)
    if (not account or account.get("account_status") != "active"
            or int(account.get("token_version", 0)) != int(item.get("token_version", -1))):
        raise Unauthenticated(REFRESH_INVALID_MESSAGE)

    response, new_item = _make_tokens(account, now=now)
    if not security.rotate_refresh(current_hash, new_item, now=now):
        # Lost a race with a concurrent refresh of the same token.
        raise Unauthenticated(REFRESH_INVALID_MESSAGE)
    return response


def logout(user_id: str, role: str, refresh_token: Optional[str], *, now: int) -> None:
    """End every session of the user (OD-21).

    Deletes the presented refresh token (if it belongs to the user) and bumps
    the token version, which invalidates all access and refresh tokens issued
    before (checked by ``utils.rbac`` and ``refresh``).
    """
    if refresh_token:
        try:
            current_hash = _refresh_hash(refresh_token)
            item = security.get_refresh(current_hash)
            if item and item.get("user_id") == user_id:
                security.delete_refresh(current_hash)
        except Unauthenticated:
            pass  # malformed token: still log the user out
    users.increment_token_version(user_id)
    audit_service.record(
        actor_id=user_id, actor_role=role, action="LOGOUT", category="security",
        target_type="USER", target_id=user_id,
    )
