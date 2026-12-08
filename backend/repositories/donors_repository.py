"""Donor profiles: table T2 ``donors`` (design 5.3; AP-04, AP-05, AP-09).

``donor_id`` equals ``user_id``. Every write goes through optimistic locking
on ``version``: callers pass the version they read, and a mismatch raises
``Conflict`` so the user can reload instead of silently overwriting a
concurrent change.

The admin list index ``by-district`` uses:

- ``admin_district_key`` = district ID
- ``admin_name_key``     = lower-case full name + "#" + donor ID

Both are maintained here whenever ``full_name`` or ``district_id`` is written,
so callers never set them directly.

Business rules (validation, consent, suppression) live in the services; this
module only reads and writes.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from repositories import base
from utils.dates import utc_timestamp
from utils.errors import Conflict, NotFound

TABLE = "donors"
_PROTECTED = frozenset({"donor_id", "version", "created_at", "admin_district_key", "admin_name_key"})
# Set once at creation (copied from the verified account; read by search) and
# never changed by an update: one account per mobile number in Phase 1.
_IMMUTABLE = frozenset({"mobile"})


def admin_name_key(full_name: str, donor_id: str) -> str:
    return f"{full_name.strip().lower()}#{donor_id}"


def _with_admin_keys(item: Mapping[str, Any]) -> dict:
    out = dict(item)
    if "district_id" in out:
        out["admin_district_key"] = out["district_id"]
    if "full_name" in out:
        out["admin_name_key"] = admin_name_key(out["full_name"], out["donor_id"])
    return out


# --- Reads ------------------------------------------------------------------

def get_donor(donor_id: str, *, consistent: bool = True) -> Optional[dict]:
    """Own profile / admin view (AP-04). Strongly consistent by default."""
    if not donor_id:
        raise NotFound()
    return base.get_item(TABLE, {"donor_id": donor_id}, consistent=consistent)


def batch_get_donors(donor_ids: Iterable[str], *, consistent: bool = True) -> Dict[str, dict]:
    """Profiles for search candidates (AP-09), keyed by donor ID."""
    ids = [d for d in dict.fromkeys(donor_ids) if d]
    if not ids:
        return {}
    items = base.batch_get(TABLE, [{"donor_id": d} for d in ids], consistent=consistent)
    return {item["donor_id"]: item for item in items}


def list_by_district(
    district_id: str,
    *,
    name_prefix: Optional[str] = None,
    limit: int = 50,
    start_key: Optional[dict] = None,
) -> Tuple[List[dict], Optional[dict]]:
    """Admin list: donors in a district, sorted by name (AP-05)."""
    if not district_id:
        raise ValueError("district_id is required.")
    values: Dict[str, Any] = {":d": district_id}
    condition = "admin_district_key = :d"
    if name_prefix:
        condition += " AND begins_with(admin_name_key, :p)"
        values[":p"] = name_prefix.strip().lower()
    return base.query(TABLE, condition, values=values, index="by-district", limit=limit, start_key=start_key)


# --- Writes -----------------------------------------------------------------

def new_donor_item(donor_id: str, fields: Mapping[str, Any], *, now: Optional[str] = None) -> dict:
    """Complete item for a new profile (version 1, timestamps, admin keys)."""
    timestamp = now or utc_timestamp()
    bad = set(fields) & _PROTECTED
    if bad:
        raise ValueError(f"Protected attributes cannot be set: {sorted(bad)}")
    item = {**fields, "donor_id": donor_id, "version": 1, "created_at": timestamp, "updated_at": timestamp}
    return _with_admin_keys(item)


def create_op(item: Mapping[str, Any]) -> dict:
    """Transaction operation: put a new profile; fails if one already exists."""
    return base.put_op(TABLE, item, condition="attribute_not_exists(donor_id)")


def _update_parts(
    donor_id: str,
    set_fields: Mapping[str, Any],
    remove_fields: Sequence[str],
    expected_version: int,
    now: Optional[str],
) -> Tuple[str, dict, dict, str]:
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
        raise ValueError("expected_version must be a positive integer.")
    bad = (set(set_fields) | set(remove_fields)) & (_PROTECTED | _IMMUTABLE)
    if bad:
        raise ValueError(f"Protected attributes cannot be changed: {sorted(bad)}")
    fields = dict(set_fields)
    if "full_name" in fields:
        fields["admin_name_key"] = admin_name_key(fields["full_name"], donor_id)
    if "district_id" in fields:
        fields["admin_district_key"] = fields["district_id"]
    fields["updated_at"] = now or utc_timestamp()

    names: Dict[str, str] = {"#version": "version"}
    values: Dict[str, Any] = {":expected": expected_version, ":one": 1}
    assignments = []
    for i, (name, value) in enumerate(fields.items()):
        names[f"#f{i}"] = name
        values[f":v{i}"] = value
        assignments.append(f"#f{i} = :v{i}")
    removals = []
    for j, name in enumerate(remove_fields):
        names[f"#r{j}"] = name
        removals.append(f"#r{j}")
    update = "SET " + ", ".join(assignments) + ", #version = #version + :one"
    if removals:
        update += " REMOVE " + ", ".join(removals)
    condition = "attribute_exists(donor_id) AND #version = :expected"
    return update, names, values, condition


def update_op(
    donor_id: str,
    set_fields: Mapping[str, Any],
    *,
    expected_version: int,
    remove_fields: Sequence[str] = (),
    now: Optional[str] = None,
) -> dict:
    """Transaction operation: versioned update of a profile."""
    update, names, values, condition = _update_parts(donor_id, set_fields, remove_fields, expected_version, now)
    return base.update_op(TABLE, {"donor_id": donor_id}, update, condition=condition, names=names, values=values)


def version_bump_op(donor_id: str, *, expected_version: int, now: Optional[str] = None) -> dict:
    """Transaction operation: only increment the version (for changes stored in other tables)."""
    return update_op(donor_id, {}, expected_version=expected_version, now=now)


def raise_for_failed_version(donor_id: str) -> None:
    """After a failed versioned write: raise ``NotFound`` or ``Conflict``."""
    if get_donor(donor_id) is None:
        raise NotFound()
    raise Conflict("Your profile was changed elsewhere. Reload and try again.")


def update_donor(
    donor_id: str,
    set_fields: Mapping[str, Any],
    *,
    expected_version: int,
    remove_fields: Sequence[str] = (),
    now: Optional[str] = None,
) -> dict:
    """Versioned update. Returns the new item, or raises ``Conflict`` / ``NotFound``."""
    update, names, values, condition = _update_parts(donor_id, set_fields, remove_fields, expected_version, now)
    try:
        return base.update_item(TABLE, {"donor_id": donor_id}, update, condition=condition, names=names, values=values)
    except base.ConditionFailed:
        raise_for_failed_version(donor_id)
        raise  # unreachable
