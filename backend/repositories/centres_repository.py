"""Blood centres: table T6 ``centres`` (design 5.3, 5.6; AP-15 to AP-17).

Index ``by-status-area``:

- ``status_area_key`` = ``authorisation_status`` (``pending`` | ``verified`` |
  ``rejected`` | ``revoked``)
- ``area_sort`` = ``<district>#<taluk>#<local_body>#<centre_id>`` (``_`` when the
  centre has no local body, Change 002)

Both are derived here from ``authorisation_status`` and the area fields on
every write, in the same request, so the public directory (status
``verified``) can never show a centre whose status has changed (BR-010).

Writes use optimistic locking on ``version``. Validation and the rules for
who may verify a centre live in the centre service (task 10.3).
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from repositories import base
from utils.dates import utc_timestamp
from utils.errors import Conflict, NotFound

TABLE = "centres"
STATUSES = ("pending", "verified", "rejected", "revoked")
_AREA_FIELDS = ("district_id", "taluk_id", "local_body_id")
# Change 002: a centre may have no local body. The index key then uses this
# placeholder (reference IDs start with a letter or digit, so it cannot clash).
NO_LOCAL_BODY = "_"
_PROTECTED = frozenset({"centre_id", "version", "created_at", "status_area_key", "area_sort"})


def _check_part(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value or "#" in value:
        raise ValueError(f"{name} is required and must not contain '#'.")
    return value


def area_sort(district_id: str, taluk_id: str, local_body_id: Optional[str], centre_id: str) -> str:
    parts = [_check_part(v, n) for v, n in ((district_id, "district_id"), (taluk_id, "taluk_id"),
                                             (local_body_id or NO_LOCAL_BODY, "local_body_id"),
                                             (centre_id, "centre_id"))]
    return "#".join(parts)


def area_prefix(district_id: Optional[str] = None, taluk_id: Optional[str] = None,
                local_body_id: Optional[str] = None) -> str:
    """Key prefix for an area filter. A narrower level requires the wider ones."""
    if local_body_id and not (district_id and taluk_id):
        raise ValueError("local_body_id requires district_id and taluk_id.")
    if taluk_id and not district_id:
        raise ValueError("taluk_id requires district_id.")
    prefix = ""
    for value, name in ((district_id, "district_id"), (taluk_id, "taluk_id"), (local_body_id, "local_body_id")):
        if value:
            prefix += _check_part(value, name) + "#"
    return prefix


# --- Reads ------------------------------------------------------------------

def get_centre(centre_id: str, *, consistent: bool = True) -> Optional[dict]:
    if not centre_id:
        raise NotFound()
    return base.get_item(TABLE, {"centre_id": centre_id}, consistent=consistent)


def list_by_status(
    status: str,
    *,
    district_id: Optional[str] = None,
    taluk_id: Optional[str] = None,
    local_body_id: Optional[str] = None,
    limit: int = 100,
    start_key: Optional[dict] = None,
) -> Tuple[List[dict], Optional[dict]]:
    """Centres with ``status``, optionally within an area (AP-15, AP-17)."""
    if status not in STATUSES:
        raise ValueError("Unknown centre status.")
    prefix = area_prefix(district_id, taluk_id, local_body_id)
    condition = "status_area_key = :s"
    values: Dict[str, Any] = {":s": status}
    if prefix:
        condition += " AND begins_with(area_sort, :p)"
        values[":p"] = prefix
    return base.query(TABLE, condition, values=values, index="by-status-area", limit=limit, start_key=start_key)


def list_all_verified(*, max_items: int = 5000) -> List[dict]:
    """Every verified centre, for radius filtering in Lambda (AP-16, design 5.6)."""
    return base.query_all(
        TABLE, "status_area_key = :s", values={":s": "verified"}, index="by-status-area", max_items=max_items
    )


# --- Writes -----------------------------------------------------------------

def new_centre_item(centre_id: str, fields: Mapping[str, Any], *, now: Optional[str] = None) -> dict:
    bad = set(fields) & _PROTECTED
    if bad:
        raise ValueError(f"Protected attributes cannot be set: {sorted(bad)}")
    status = fields.get("authorisation_status", "pending")
    if status not in STATUSES:
        raise ValueError("Unknown centre status.")
    timestamp = now or utc_timestamp()
    item = {**fields, "centre_id": centre_id, "authorisation_status": status,
            "version": 1, "created_at": timestamp, "updated_at": timestamp}
    item["status_area_key"] = status
    item["area_sort"] = area_sort(item.get("district_id"), item.get("taluk_id"), item.get("local_body_id"), centre_id)
    return item


def create_centre(item: Mapping[str, Any], *, extra_ops: Sequence[dict] = ()) -> None:
    """Store a new centre (built with ``new_centre_item``)."""
    ops = [base.put_op(TABLE, item, condition="attribute_not_exists(centre_id)"), *extra_ops]
    try:
        base.transact_write(ops)
    except base.ConditionFailed as exc:
        if exc.reasons and exc.reasons[0] == "ConditionalCheckFailed":
            raise Conflict("A centre with this ID already exists.") from None
        raise


def update_centre(
    centre_id: str,
    set_fields: Mapping[str, Any],
    *,
    expected_version: int,
    current: Mapping[str, Any],
    remove_fields: Sequence[str] = (),
    extra_ops: Sequence[dict] = (),
    now: Optional[str] = None,
) -> dict:
    """Versioned update. Index keys are recomputed from ``current`` + changes.

    ``current`` is the item as read by the caller (same version). Returns the
    merged item. Raises ``Conflict`` on a stale version, ``NotFound`` if the
    centre no longer exists.
    """
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
        raise ValueError("expected_version must be a positive integer.")
    if current.get("version") != expected_version:
        raise ValueError("current must be the item read at expected_version.")
    bad = (set(set_fields) | set(remove_fields)) & _PROTECTED
    if bad:
        raise ValueError(f"Protected attributes cannot be changed: {sorted(bad)}")
    if set(remove_fields) & {"district_id", "taluk_id", "authorisation_status"}:
        raise ValueError("District, taluk and status cannot be removed.")
    fields = dict(set_fields)
    merged = {**current, **fields}
    status = merged.get("authorisation_status")
    if status not in STATUSES:
        raise ValueError("Unknown centre status.")
    fields["status_area_key"] = status
    local_body = None if "local_body_id" in remove_fields else merged.get("local_body_id")
    fields["area_sort"] = area_sort(merged.get("district_id"), merged.get("taluk_id"), local_body, centre_id)
    fields["updated_at"] = now or utc_timestamp()

    names: Dict[str, str] = {"#version": "version"}
    values: Dict[str, Any] = {":expected": expected_version, ":one": 1}
    assignments = []
    for i, (name, value) in enumerate(fields.items()):
        names[f"#f{i}"] = name
        values[f":v{i}"] = value
        assignments.append(f"#f{i} = :v{i}")
    update = "SET " + ", ".join(assignments) + ", #version = #version + :one"
    if remove_fields:
        removals = []
        for j, name in enumerate(remove_fields):
            names[f"#r{j}"] = name
            removals.append(f"#r{j}")
        update += " REMOVE " + ", ".join(removals)
    ops = [
        base.update_op(TABLE, {"centre_id": centre_id}, update,
                       condition="attribute_exists(centre_id) AND #version = :expected", names=names, values=values),
        *extra_ops,
    ]
    try:
        base.transact_write(ops)
    except base.ConditionFailed:
        if get_centre(centre_id) is None:
            raise NotFound("The centre was not found.") from None
        raise Conflict("This centre was changed elsewhere. Reload and try again.") from None
    result = {**merged, **fields, "version": expected_version + 1}
    for name in remove_fields:
        result.pop(name, None)
    return result
