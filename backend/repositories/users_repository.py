"""Accounts and roles: table T1 ``users`` (design 5.3; AP-01 to AP-03).

Items:

- Account: ``user_id`` (UUID), ``mobile`` (E.164, encrypted at rest by the
  table key), ``mobile_hash``, ``role``, ``staff_role`` (admins only, sparse
  GSI), ``account_status``, ``token_version``, timestamps.
- Mobile guard: ``user_id = "MOBILE#<mobile_hash>"`` with ``owner_user_id``.
  Written in the same transaction as the account, it makes one account per
  mobile number a hard guarantee (a GSI cannot enforce uniqueness). Lookups by
  mobile read the guard with a strongly consistent read.

``token_version`` is incremented on logout, suspension, deactivation and role
changes; tokens carrying an older version are rejected (design 7.3, 7.4).

Callers pass ``mobile_hash`` (computed with ``utils.crypto.mobile_hash``);
this module never logs mobile numbers.
"""

from __future__ import annotations

from typing import Any, List, Mapping, Optional

from repositories import base
from utils.crypto import new_uuid
from utils.dates import utc_timestamp
from utils.errors import Conflict, NotFound

TABLE = "users"
GUARD_PREFIX = "MOBILE#"

ROLES = ("donor", "admin", "super_admin")
STAFF_ROLES = ("admin", "super_admin")
STATUSES = ("active", "suspended", "deactivated")


def _guard_key(mobile_hash: str) -> dict:
    if not mobile_hash:
        raise ValueError("mobile_hash is required.")
    return {"user_id": GUARD_PREFIX + mobile_hash}


def _check_user_id(user_id: str) -> None:
    if not user_id or user_id.startswith(GUARD_PREFIX):
        raise NotFound()


def _public(item: Optional[dict]) -> Optional[dict]:
    """Drop guard items; return accounts only."""
    if not item or item.get("user_id", "").startswith(GUARD_PREFIX):
        return None
    return item


# --- Reads ------------------------------------------------------------------

def get_user(user_id: str, *, consistent: bool = True) -> Optional[dict]:
    """Account by ID (AP-02). Strongly consistent by default for token checks."""
    _check_user_id(user_id)
    return _public(base.get_item(TABLE, {"user_id": user_id}, consistent=consistent))


def find_user_id_by_mobile_hash(mobile_hash: str) -> Optional[str]:
    """User ID for a mobile number via its guard item (AP-01), consistent read."""
    guard = base.get_item(TABLE, _guard_key(mobile_hash), consistent=True)
    return guard.get("owner_user_id") if guard else None


def find_user_by_mobile_hash(mobile_hash: str) -> Optional[dict]:
    user_id = find_user_id_by_mobile_hash(mobile_hash)
    return get_user(user_id) if user_id else None


# --- Writes -----------------------------------------------------------------

PIN_FIELDS = ("pin_hash", "pin_salt", "pin_iterations")


def new_account_item(mobile_e164: str, mobile_hash: str, role: str = "donor", *, now: Optional[str] = None,
                     pin_fields: Optional[dict] = None) -> dict:
    """A new account item. ``pin_fields`` come from ``utils.pin.hash_pin`` (Change 001)."""
    if role not in ROLES:
        raise ValueError("Unknown role.")
    if not mobile_e164.startswith("+91") or len(mobile_e164) != 13:
        raise ValueError("Mobile number must be E.164 (+91 and 10 digits).")
    timestamp = now or utc_timestamp()
    if pin_fields is not None and set(pin_fields) != set(PIN_FIELDS):
        raise ValueError("pin_fields must be the output of utils.pin.hash_pin.")
    item = {
        "user_id": new_uuid(),
        "mobile": mobile_e164,
        "mobile_hash": mobile_hash,
        "role": role,
        "account_status": "active",
        "token_version": 0,
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    if role in STAFF_ROLES:
        item["staff_role"] = role
    if pin_fields is not None:
        item.update(pin_fields)
        item["pin_set_at"] = timestamp
    return item


def set_pin_op(user_id: str, pin_fields: dict, *, now: Optional[str] = None) -> dict:
    """Transaction operation: replace the PIN hash and end existing sessions (PIN reset, Req 17.8)."""
    if set(pin_fields) != set(PIN_FIELDS):
        raise ValueError("pin_fields must be the output of utils.pin.hash_pin.")
    _check_user_id(user_id)
    timestamp = now or utc_timestamp()
    return base.update_op(
        TABLE,
        {"user_id": user_id},
        "SET pin_hash = :h, pin_salt = :s, pin_iterations = :i, pin_set_at = :now, updated_at = :now "
        "ADD token_version :one",
        condition="attribute_exists(user_id)",
        values={":h": pin_fields["pin_hash"], ":s": pin_fields["pin_salt"], ":i": pin_fields["pin_iterations"],
                ":now": timestamp, ":one": 1},
    )


def create_account_ops(account: dict) -> List[dict]:
    """Transaction operations that create ``account`` and its mobile guard.

    Exposed so callers can add further operations (for example an audit
    event) to the same transaction.
    """
    return [
        base.put_op(TABLE, account, condition="attribute_not_exists(user_id)"),
        base.put_op(
            TABLE,
            {**_guard_key(account["mobile_hash"]), "owner_user_id": account["user_id"], "created_at": account["created_at"]},
            condition="attribute_not_exists(user_id)",
        ),
    ]


def delete_donor_account_ops(account: Mapping[str, Any]) -> List[dict]:
    """Transaction operations that delete a donor account and its mobile guard (Change 003).

    The account delete only succeeds while the role is still ``donor``. The
    guard is deleted only if it belongs to this account; a guard that is
    already gone does not block the deletion.
    """
    user_id = account["user_id"]
    _check_user_id(user_id)
    ops = [base.delete_op(TABLE, {"user_id": user_id}, condition="attribute_exists(user_id) AND #role = :donor",
                          names={"#role": "role"}, values={":donor": "donor"})]
    if account.get("mobile_hash"):
        ops.append(base.delete_op(TABLE, _guard_key(account["mobile_hash"]),
                                  condition="attribute_not_exists(user_id) OR owner_user_id = :owner",
                                  values={":owner": user_id}))
    return ops


def create_account(mobile_e164: str, mobile_hash: str, role: str = "donor", *, now: Optional[str] = None) -> dict:
    """Create an account. Raises ``Conflict`` if the mobile number already has one."""
    account = new_account_item(mobile_e164, mobile_hash, role, now=now)
    try:
        base.transact_write(create_account_ops(account))
    except base.ConditionFailed:
        raise Conflict("An account already exists for this mobile number.") from None
    return account


def _update_existing(user_id: str, update: str, *, names=None, values=None, condition: Optional[str] = None) -> dict:
    _check_user_id(user_id)
    full_condition = "attribute_exists(user_id)" + (f" AND ({condition})" if condition else "")
    try:
        return base.update_item(TABLE, {"user_id": user_id}, update, condition=full_condition, names=names, values=values)
    except base.ConditionFailed:
        # Either the account does not exist or the caller's extra condition failed.
        existing = base.get_item(TABLE, {"user_id": user_id}, consistent=True)
        if not _public(existing):
            raise NotFound() from None
        raise


def status_update_op(user_id: str, status: str, *, now: Optional[str] = None) -> dict:
    """Transaction operation: set ``account_status`` and invalidate tokens."""
    if status not in STATUSES:
        raise ValueError("Unknown account status.")
    _check_user_id(user_id)
    return base.update_op(
        TABLE,
        {"user_id": user_id},
        "SET account_status = :s, updated_at = :now ADD token_version :one",
        condition="attribute_exists(user_id)",
        values={":s": status, ":now": now or utc_timestamp(), ":one": 1},
    )


def set_status(user_id: str, status: str, *, now: Optional[str] = None) -> dict:
    """Set the account status and invalidate existing tokens. Returns the updated account."""
    if status not in STATUSES:
        raise ValueError("Unknown account status.")
    return _update_existing(
        user_id,
        "SET account_status = :s, updated_at = :now ADD token_version :one",
        values={":s": status, ":now": now or utc_timestamp(), ":one": 1},
    )


def set_role(user_id: str, role: str, *, now: Optional[str] = None) -> dict:
    """Change the role (and ``staff_role``) and invalidate existing tokens."""
    if role not in ROLES:
        raise ValueError("Unknown role.")
    timestamp = now or utc_timestamp()
    if role in STAFF_ROLES:
        update = "SET #role = :r, staff_role = :r, updated_at = :now ADD token_version :one"
    else:
        update = "SET #role = :r, updated_at = :now REMOVE staff_role ADD token_version :one"
    return _update_existing(user_id, update, names={"#role": "role"}, values={":r": role, ":now": timestamp, ":one": 1})


def increment_token_version(user_id: str, *, now: Optional[str] = None) -> dict:
    """Invalidate every token issued to the user (logout everywhere, OD-21)."""
    return _update_existing(
        user_id,
        "SET updated_at = :now ADD token_version :one",
        values={":now": now or utc_timestamp(), ":one": 1},
    )
