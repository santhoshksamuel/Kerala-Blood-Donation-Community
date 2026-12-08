"""Willingness locations: validation and search-index items (design 5.3 T3, 5.5; Req 6.1-6.5, 9.3).

``validate_locations(raw)``
    Each entry is ``{district_id, taluk_id, local_body_id?, town_id?}``. The local
    body is optional (Change 004) and a town needs a local body.
    Rules: at least one location (A-01), at most ``max_willingness_locations``
    (platform setting, OD-06), no duplicates, every area valid and active in
    the reference data and consistent district -> taluk -> local body -> town.
    All problems are reported together with paths such as
    ``willingness_locations[1].taluk_id``.

``build_items(donor_id, blood_group, locations, existing=...)``
    Search-index items for table T3. Verified coordinates already set by an
    administrator on an unchanged location are kept. Geo keys
    (``geo3_key`` / ``geo4_key``) are written only when the item has verified
    coordinates, so unverified locations never appear in radius search
    (Req 9.3, 9.5).

``rekey_for_blood_group(items, blood_group)``
    Same items with every blood-group-dependent key rebuilt (``bg_district``
    and geo keys) for a blood-group change.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from repositories import donor_locations_repository as locs
from services import reference_service
from utils import config, validation as v
from utils.errors import ValidationError
from utils.geo import geohash_encode

FIELD = "willingness_locations"
COORD_FIELDS = ("lat", "lng", "coords_source", "coords_verified_by", "coords_verified_at")

LOCATION_SCHEMA = {
    "district_id": v.Field(v.ref_id()),
    "taluk_id": v.Field(v.ref_id()),
    "local_body_id": v.Field(v.ref_id(), required=False, nullable=True),   # optional (Change 004)
    "town_id": v.Field(v.ref_id(), required=False, nullable=True),
}
TOWN_NEEDS_LOCAL_BODY = "Choose a local body before choosing a town."


def validate_locations(raw: Any, *, field: str = FIELD) -> List[dict]:
    """Validate the donor's list. Returns entries with display names, or raises ``ValidationError``."""
    limit = config.get_settings()["max_willingness_locations"]
    if not isinstance(raw, list):
        raise ValidationError(fields={field: "Must be a list."})
    if not raw:
        raise ValidationError(fields={field: "Add at least one location where you are willing to donate."})
    if len(raw) > limit:
        raise ValidationError(fields={field: f"Add no more than {limit} locations."})

    errors: Dict[str, str] = {}
    seen: Dict[tuple, int] = {}
    result: List[dict] = []
    for index, raw_entry in enumerate(raw):
        # Shape checks per item, so every item is checked and all errors are reported together.
        try:
            entry = v.validate(raw_entry, LOCATION_SCHEMA)
        except ValidationError as exc:
            for key, message in (exc.fields or {"": exc.message}).items():
                errors[f"{field}[{index}]" + (f".{key}" if key else "")] = message
            continue
        town = entry.get("town_id") or None
        local_body = entry.get("local_body_id") or None
        if town and not local_body:
            errors[f"{field}[{index}].town_id"] = TOWN_NEEDS_LOCAL_BODY
            continue
        key = (entry["district_id"], entry["taluk_id"], local_body, town)
        if key in seen:
            errors[f"{field}[{index}]"] = "This location is already in your list."
            continue
        seen[key] = index
        names = reference_service.validate_area(
            entry["district_id"], entry["taluk_id"], local_body, town,
            field_prefix=f"{field}[{index}].", raise_errors=False, local_body_required=False,
        )
        if "errors" in names:
            errors.update(names["errors"])
            continue
        result.append({
            "district_id": entry["district_id"],
            "taluk_id": entry["taluk_id"],
            "local_body_id": local_body,
            "town_id": town,
            "area_label": reference_service.area_label(names),
        })
    if errors:
        raise ValidationError(fields=errors)
    return result


def _geo_keys(item: dict, blood_group: str) -> dict:
    out = {k: val for k, val in item.items() if k not in ("geo3_key", "geo4_key")}
    lat, lng = out.get("lat"), out.get("lng")
    if isinstance(lat, (int, float)) and isinstance(lng, (int, float)) and out.get("coords_verified_at"):
        out["geo3_key"] = f"{blood_group}#{geohash_encode(lat, lng, 3)}"
        out["geo4_key"] = f"{blood_group}#{geohash_encode(lat, lng, 4)}"
    return out


def build_items(
    donor_id: str,
    blood_group: str,
    locations: Sequence[Mapping[str, Any]],
    *,
    existing: Iterable[Mapping[str, Any]] = (),
) -> List[dict]:
    """Index items for validated ``locations`` (output of ``validate_locations``)."""
    if not donor_id or not blood_group:
        raise ValueError("donor_id and blood_group are required.")
    previous = {i["location_key"]: i for i in existing}
    items: List[dict] = []
    for loc in locations:
        town = loc.get("town_id") or None
        local_body = loc.get("local_body_id") or None
        key = locs.location_key(loc["district_id"], loc["taluk_id"], local_body, town)
        item = {
            "donor_id": donor_id,
            "location_key": key,
            "kind": "WILL",
            "district_id": loc["district_id"],
            "taluk_id": loc["taluk_id"],
            "town_id": town or locs.NO_TOWN,
            "bg_district": f"{blood_group}#{loc['district_id']}",
            "area_sort": f"{loc['taluk_id']}#{local_body or locs.NO_LOCAL_BODY}#{town or locs.NO_TOWN}#{donor_id}",
            "area_label": loc["area_label"],
        }
        if local_body:
            item["local_body_id"] = local_body
        old = previous.get(key)
        if old:  # keep administrator-verified coordinates on an unchanged location
            item.update({f: old[f] for f in COORD_FIELDS if f in old})
        items.append(_geo_keys(item, blood_group))
    return items


def rekey_for_blood_group(items: Iterable[Mapping[str, Any]], blood_group: str) -> List[dict]:
    """Rebuild every blood-group-dependent key (for a blood-group change)."""
    out = []
    for item in items:
        updated = dict(item)
        updated["bg_district"] = f"{blood_group}#{updated['district_id']}"
        out.append(_geo_keys(updated, blood_group))
    return out


def with_verified_coordinates(item: Mapping[str, Any], blood_group: str, *, lat: float, lng: float,
                              source: str, verified_by: str, verified_at: str) -> dict:
    """Item with administrator-verified coordinates and geo keys (used by task 11.3)."""
    updated = {**item, "lat": float(lat), "lng": float(lng), "coords_source": source,
               "coords_verified_by": verified_by, "coords_verified_at": verified_at}
    return _geo_keys(updated, blood_group)


def without_coordinates(item: Mapping[str, Any]) -> dict:
    """Item with coordinates and geo keys removed (used by task 11.3)."""
    return {k: val for k, val in item.items() if k not in COORD_FIELDS + ("geo3_key", "geo4_key")}


# --- Replace own locations (task 6.2; Req 6.6, 6.7) ----------------------------

REPLACE_SCHEMA = {
    "version": v.Field(v.integer(1)),
    "locations": v.Field(lambda x: x),  # checked by validate_locations
}


def view(items: Iterable[Mapping[str, Any]]) -> List[dict]:
    """Donor-facing view of index items (no internal keys)."""
    return [
        {"district_id": i["district_id"], "taluk_id": i["taluk_id"], "local_body_id": i.get("local_body_id"),
         "town_id": None if i.get("town_id") in (None, locs.NO_TOWN) else i["town_id"],
         "label": i.get("area_label"), "coordinates_verified": bool(i.get("coords_verified_at"))}
        for i in items
    ]


def replace_for_donor(account: Mapping[str, Any], body: Any, *, now: Optional[str] = None) -> dict:
    """``PUT /donors/me/willingness-locations``: replace the caller's whole list atomically.

    Body: ``{"version": <profile version>, "locations": [...]}``. One
    transaction deletes removed locations, writes the new set, bumps the
    profile version and records ``WILLINGNESS_UPDATED``. Search therefore
    never sees a partly updated set, and a concurrent change gets ``Conflict``.
    Administrator-verified coordinates are kept for unchanged locations.
    Returns ``{"willingness_locations": [...], "version": <new version>}``.
    """
    from repositories import donors_repository as donors
    from services import audit_service
    from utils.dates import utc_timestamp
    from utils.errors import Conflict, NotFound

    user_id = account["user_id"]
    data = v.validate(body, REPLACE_SCHEMA)
    donor = donors.get_donor(user_id)
    if donor is None:
        raise NotFound("You have not created a donor profile yet.")
    if data["version"] != donor.get("version"):
        raise Conflict("Your profile was changed elsewhere. Reload and try again.")
    validated = validate_locations(data["locations"], field="locations")

    current = locs.list_for_donor(user_id)
    items = build_items(user_id, donor["blood_group"], validated, existing=current)
    old_keys = {i["location_key"] for i in current}
    new_keys = {i["location_key"] for i in items}
    timestamp = now or utc_timestamp()
    audit_op = audit_service.record_op(
        actor_id=user_id, actor_role=account.get("role", "donor"), action="WILLINGNESS_UPDATED", category="donor",
        target_type="DONOR", target_id=user_id,
        details={"count": len(items), "added": len(new_keys - old_keys), "removed": len(old_keys - new_keys)},
    )
    locs.replace_locations(user_id, items, expected_version=data["version"], extra_ops=[audit_op], now=timestamp)
    return {"willingness_locations": view(items), "version": data["version"] + 1}
