"""Willingness locations and donor search index: table T3 ``donor-locations``
(design 5.3, 5.5; AP-06 to AP-08).

One item per willingness location. Key attributes:

- ``donor_id`` (PK), ``location_key`` (SK) =
  ``WILL#<district>#<taluk>#<local_body or "_">#<town or "-">``
- ``bg_district`` = ``<blood_group>#<district>``           (GSI ``by-area`` PK)
- ``area_sort``   = ``<taluk>#<local_body or "_">#<town or "-">#<donor_id>`` (SK)
- ``geo3_key`` / ``geo4_key`` = ``<blood_group>#<geohash>`` (sparse GSIs),
  present only when the location has verified coordinates.

Building these attributes from validated input is the willingness service's
job (task 6.1). This module stores and queries them.

Replacing a donor's set is a single transaction that also carries the
donor's versioned update, so search never sees a half-updated set and two
concurrent replacements cannot both succeed (Req 6.6).
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from repositories import base
from repositories import donors_repository

TABLE = "donor-locations"
LOGICAL = "donor_locations"
KEY_PREFIX = "WILL#"
NO_TOWN = "-"
# Change 004: the local body is optional. Keys then carry this placeholder where
# the local body would be (the same one centres use). Reference IDs start with a
# letter or digit, so it cannot clash with a real local body.
NO_LOCAL_BODY = "_"


def location_key(district_id: str, taluk_id: str, local_body_id: Optional[str] = None,
                 town_id: Optional[str] = None) -> str:
    for part in (district_id, taluk_id):
        if not part or "#" in part:
            raise ValueError("Location identifiers are required and must not contain '#'.")
    if local_body_id and "#" in local_body_id:
        raise ValueError("Location identifiers must not contain '#'.")
    if town_id and "#" in town_id:
        raise ValueError("Location identifiers must not contain '#'.")
    if town_id and not local_body_id:
        raise ValueError("A town needs a local body.")
    return f"{KEY_PREFIX}{district_id}#{taluk_id}#{local_body_id or NO_LOCAL_BODY}#{town_id or NO_TOWN}"


# --- Reads ------------------------------------------------------------------

def list_for_donor(donor_id: str, *, consistent: bool = True) -> List[dict]:
    """All locations of one donor (AP-06)."""
    return base.query_all(
        LOGICAL,
        "donor_id = :d",
        values={":d": donor_id},
        consistent=consistent,
        max_items=100,
    )


def query_area(
    blood_group: str,
    district_id: str,
    *,
    area_prefix: str = "",
    limit: int = 200,
    start_key: Optional[dict] = None,
) -> Tuple[List[dict], Optional[dict]]:
    """Area search page (AP-07).

    ``area_prefix`` narrows within the district, for example ``"<taluk>#"``,
    ``"<taluk>#<local_body>#"`` or ``"<taluk>#<local_body>#<town>#"``.
    """
    if not blood_group or not district_id:
        raise ValueError("blood_group and district_id are required.")
    values: Dict[str, Any] = {":pk": f"{blood_group}#{district_id}"}
    condition = "bg_district = :pk"
    if area_prefix:
        condition += " AND begins_with(area_sort, :prefix)"
        values[":prefix"] = area_prefix
    return base.query(LOGICAL, condition, values=values, index="by-area", limit=limit, start_key=start_key)


def query_geo_cell(
    precision: int,
    blood_group: str,
    geohash: str,
    *,
    limit: int = 500,
    start_key: Optional[dict] = None,
) -> Tuple[List[dict], Optional[dict]]:
    """Radius-search candidates in one geohash cell (AP-08)."""
    if precision not in (3, 4) or len(geohash) != precision:
        raise ValueError("Geohash precision must be 3 or 4 and match the cell length.")
    attribute = f"geo{precision}_key"
    return base.query(
        LOGICAL,
        f"{attribute} = :cell",
        values={":cell": f"{blood_group}#{geohash}"},
        index=f"by-geo{precision}",
        limit=limit,
        start_key=start_key,
    )


# --- Writes -----------------------------------------------------------------

def _check_items(donor_id: str, items: Sequence[Mapping[str, Any]]) -> None:
    seen = set()
    for item in items:
        if item.get("donor_id") != donor_id:
            raise ValueError("Every location must belong to the donor being updated.")
        key = item.get("location_key", "")
        if not key.startswith(KEY_PREFIX):
            raise ValueError("Invalid location_key.")
        if key in seen:
            raise ValueError("Duplicate location.")
        seen.add(key)


def put_ops(donor_id: str, items: Sequence[Mapping[str, Any]]) -> List[dict]:
    """Transaction operations that write ``items`` (used when creating a profile)."""
    _check_items(donor_id, items)
    return [base.put_op(LOGICAL, item) for item in items]


def replace_ops(
    donor_id: str,
    current_items: Iterable[Mapping[str, Any]],
    new_items: Sequence[Mapping[str, Any]],
) -> List[dict]:
    """Operations turning ``current_items`` into ``new_items`` (deletes + puts)."""
    _check_items(donor_id, new_items)
    new_keys = {item["location_key"] for item in new_items}
    ops = [
        base.delete_op(LOGICAL, {"donor_id": donor_id, "location_key": item["location_key"]})
        for item in current_items
        if item["location_key"] not in new_keys
    ]
    ops.extend(base.put_op(LOGICAL, item) for item in new_items)
    return ops


def replace_locations(
    donor_id: str,
    new_items: Sequence[Mapping[str, Any]],
    *,
    expected_version: int,
    donor_set_fields: Optional[Mapping[str, Any]] = None,
    donor_remove_fields: Sequence[str] = (),
    extra_ops: Sequence[dict] = (),
    now: Optional[str] = None,
) -> None:
    """Atomically replace all locations and bump the donor's version.

    ``donor_set_fields`` lets the caller change profile fields in the same
    transaction (for example a blood-group change that re-keys every
    location). ``extra_ops`` can add, for instance, an audit event.
    Raises ``Conflict`` if the profile version changed, ``NotFound`` if the
    donor does not exist.
    """
    current = list_for_donor(donor_id)
    ops = replace_ops(donor_id, current, new_items)
    ops.append(
        donors_repository.update_op(
            donor_id, donor_set_fields or {}, expected_version=expected_version,
            remove_fields=donor_remove_fields, now=now
        )
    )
    ops.extend(extra_ops)
    try:
        base.transact_write(ops)
    except base.ConditionFailed:
        donors_repository.raise_for_failed_version(donor_id)
