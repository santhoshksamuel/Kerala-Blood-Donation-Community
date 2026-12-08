"""Blood centre directory (design 5.6, 9.2; Req 14, BR-010).

Task 10.1 (this part): the public directory, ``GET /centres``.
Task 10.3 adds centre management (create, update, verify).

Rules:

- Only centres with ``authorisation_status == "verified"`` are ever returned
  (Req 14.4, BR-010). Pending, rejected and revoked centres are visible to
  administrators only.
- Optional area filter: district, then taluk, then local body (each narrower
  level needs the wider ones).
- Optional radius (``radius_km`` + ``origin_town_id``): same rules as donor
  radius search (``search_service``): fixed 20/30/50/100 km or a custom value
  within the settings, origin from the town's verified ``ref_point``, the
  ``radius_search_enabled`` setting, and the ``RADIUS_DISABLED`` /
  ``RADIUS_FALLBACK_AREA`` notices. Centres with verified coordinates inside
  the radius come first by distance; centres without verified coordinates in
  the selected area follow with no distance (design 5.6, Req 14.7). A centre
  never gets a distance unless both it and the origin are verified.
- Every verified centre is read once and cached for 60 seconds per Lambda
  container (design 5.6); filters run in memory. With more than about 5,000
  verified centres this should move to the geohash scheme used for donors.

Each result: ``centre_id``, ``name``, ``address``, ``phone``,
``authorisation_status``, ``directions_url`` (or ``None``), ``distance``
(band text or ``None``).
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

from repositories import centres_repository as centres
from services import search_service
from utils import config, geo
from utils import validation as v
from utils.errors import ValidationError

CACHE_SECONDS = 60
MAX_CENTRES = 5000
PUBLIC_FIELDS = ("centre_id", "name", "address", "phone", "authorisation_status", "directions_url",
                 "ownership", "category", "category_note", "naco_supported")
NO_RESULTS_MESSAGE = "No verified blood centres were found for this area."
# Change 002: area search widens local body -> taluk -> district (Req 14.9).
WIDENED_TO_TALUK = "No blood centres are listed for this local body. Showing centres in {taluk} taluk."
WIDENED_TO_DISTRICT = "No blood centres are listed for this {level}. Showing centres in {district} district."

_cache_lock = threading.Lock()
_cache: Optional[Tuple[float, List[dict]]] = None

QUERY_SCHEMA = {
    "district_id": v.Field(v.ref_id(), required=False),
    "taluk_id": v.Field(v.ref_id(), required=False),
    "local_body_id": v.Field(v.ref_id(), required=False),
    "radius_km": v.Field(v.string(1, 10), required=False),
    "origin_town_id": v.Field(v.ref_id(), required=False),
}


def clear_cache() -> None:
    global _cache
    with _cache_lock:
        _cache = None


def verified_centres(*, now: Optional[float] = None) -> List[dict]:
    """All verified centres, cached for ``CACHE_SECONDS``."""
    global _cache
    current = time.time() if now is None else now
    with _cache_lock:
        if _cache and current - _cache[0] < CACHE_SECONDS:
            return list(_cache[1])
    items = [c for c in centres.list_all_verified(max_items=MAX_CENTRES) if c.get("authorisation_status") == "verified"]
    with _cache_lock:
        _cache = (current, items)
    return list(items)


def _in_area(centre: Mapping[str, Any], area: Mapping[str, Optional[str]]) -> bool:
    return all(not area.get(k) or centre.get(k) == area[k] for k in ("district_id", "taluk_id", "local_body_id"))


def _coords(centre: Mapping[str, Any]) -> Optional[Tuple[float, float]]:
    point = centre.get("coords") or {}
    if not point.get("verified"):
        return None
    try:
        return float(point["lat"]), float(point["lng"])
    except (KeyError, TypeError, ValueError):
        return None


def public_view(centre: Mapping[str, Any], distance_km: Optional[float] = None) -> dict:
    out = {k: centre.get(k) for k in PUBLIC_FIELDS}
    out["source_note"] = (centre.get("source") or {}).get("note")
    out["distance"] = geo.distance_band(distance_km) if distance_km is not None else None
    return out


def _area_name(ref_type: str, item_id: str, parent: Optional[str] = None) -> str:
    from repositories import reference_repository as ref

    try:
        item = ref.get_item(ref_type, item_id, parent=parent) if parent else ref.get_item(ref_type, item_id)
    except ValueError:
        item = None
    return (item or {}).get("name_en") or item_id


def _widen(candidates: List[dict], area: Mapping[str, Optional[str]]) -> Tuple[List[dict], Optional[str], Optional[str]]:
    """Centres in ``area``; if none, the taluk's, then the district's. Returns ``(centres, widened_to, notice)``."""
    found = [c for c in candidates if _in_area(c, area)]
    if found or not area.get("district_id"):
        return found, None, None
    if area.get("local_body_id"):
        taluk_area = {**area, "local_body_id": None}
        found = [c for c in candidates if _in_area(c, taluk_area)]
        if found:
            taluk = _area_name("taluk", area["taluk_id"], area["district_id"])
            return found, "taluk", WIDENED_TO_TALUK.format(taluk=taluk)
    if area.get("taluk_id"):
        district_area = {"district_id": area["district_id"], "taluk_id": None, "local_body_id": None}
        found = [c for c in candidates if _in_area(c, district_area)]
        if found:
            level = "local body or its taluk" if area.get("local_body_id") else "taluk"
            district = _area_name("district", area["district_id"])
            return found, "district", WIDENED_TO_DISTRICT.format(level=level, district=district)
    return [], None, None


def _validate(query: Mapping[str, Any]) -> Tuple[Dict[str, Optional[str]], Optional[float], Optional[str]]:
    """Returns ``(area, radius_km, origin_town_id)``."""
    data = v.validate(dict(query or {}), QUERY_SCHEMA)
    area = {k: data.get(k) for k in ("district_id", "taluk_id", "local_body_id")}
    radius_raw, origin = data.get("radius_km"), data.get("origin_town_id")
    if bool(radius_raw) != bool(origin):
        field = "origin_town_id" if radius_raw else "radius_km"
        raise ValidationError(fields={field: "Send both radius_km and origin_town_id for a distance search."})
    if area["taluk_id"] and not area["district_id"]:
        raise ValidationError(fields={"district_id": "Choose a district before choosing a taluk."})
    radius_km = None
    if radius_raw:
        try:
            radius_km = search_service.validate_radius_km(float(radius_raw))
        except ValueError:
            raise ValidationError(fields={"radius_km": "Enter the distance in kilometres."}) from None
        if not area["local_body_id"]:
            raise ValidationError(fields={"local_body_id": "Choose the local body of the search origin."})
    if area["district_id"]:
        # Same hierarchy checks as donor search (taluk in district, local body in taluk, town in local body).
        search_service.validate_area_criteria({**area, "town_id": origin})
    return area, radius_km, origin


def list_public(query: Mapping[str, Any], *, now: Optional[float] = None) -> dict:
    """``GET /centres``. Returns ``{"results", "notices", "message"?}``."""
    area, radius_km, origin_town = _validate(query)
    candidates = verified_centres(now=now)
    notices: List[str] = []
    results: List[dict] = []
    widened_to: Optional[str] = None

    origin = None
    if radius_km is not None:
        if not config.get_settings()["radius_search_enabled"]:
            notices.append(search_service.NOTICE_RADIUS_DISABLED)
        else:
            criteria = search_service.AreaCriteria(area["district_id"], area["taluk_id"], area["local_body_id"], origin_town)
            origin = search_service.verified_origin(criteria)
            if origin is None:
                notices.append(search_service.NOTICE_RADIUS_FALLBACK)

    if origin is not None:
        near = []
        for c in candidates:
            point = _coords(c)
            if point is None:
                continue
            distance = geo.haversine_km(origin[0], origin[1], point[0], point[1])
            if distance <= radius_km:
                near.append((distance, c))
        near.sort(key=lambda pair: (pair[0], pair[1].get("name") or ""))
        results.extend(public_view(c, d) for d, c in near)
        # Centres without verified coordinates in the selected area: no distance.
        others = [c for c in candidates if _coords(c) is None and _in_area(c, area)]
    else:
        others, widened_to, notice = _widen(candidates, area)
        if notice:
            notices.append(notice)
    others.sort(key=lambda c: ((c.get("name") or "").lower(), c.get("centre_id") or ""))
    results.extend(public_view(c) for c in others)

    response = {"results": results, "notices": notices, "widened_to": widened_to}
    if not results:
        response["message"] = NO_RESULTS_MESSAGE
    return response


# =============================================================================
# Centre management (task 10.3; Req 14.3, 14.6, 15; BR-010). Routes in 11.5.
# =============================================================================
#
# - New centres start as ``pending``: they are not public until verified.
# - Status changes:
#       pending  -> verified | rejected
#       verified -> revoked
#       rejected -> pending | verified
#       revoked  -> pending | verified
#   Moving to ``verified`` needs ``evidence_reference`` in the same request
#   (AD-009); the server sets ``verified_by`` / ``verified_at``. Leaving
#   ``verified`` removes them (the audit trail keeps the history).
# - ``directions_url``: HTTPS on a host from the ``directions_allowed_hosts``
#   setting (Req 14.6). ``phone``: mobile or landline with STD code.
# - ``coords`` (optional, admin-entered): ``{"lat", "lng"}`` within Kerala, or
#   ``null`` to remove. Stored as verified with who/when.
# - Updates are versioned; every change writes an audit event in the same
#   transaction (``CENTRE_CREATED``, ``CENTRE_UPDATED``,
#   ``CENTRE_STATUS_CHANGED``; category ``centre``).
# - The public directory caches verified centres for 60 s per container, so a
#   revoked centre can stay visible for up to about 2 minutes (server cache +
#   browser cache).

from services import audit_service, reference_service  # noqa: E402
from utils.crypto import new_uuid  # noqa: E402
from utils.dates import utc_timestamp  # noqa: E402
from utils.errors import Conflict, Forbidden, NotFound  # noqa: E402

ADMIN_ROLES = ("admin", "super_admin")
TRANSITIONS = {
    "pending": {"verified", "rejected"},
    "verified": {"revoked"},
    "rejected": {"pending", "verified"},
    "revoked": {"pending", "verified"},
}
EVIDENCE_MESSAGE = "Enter the evidence reference used to verify this centre."
NOT_FOUND_MESSAGE = "The centre was not found."
_ADMIN_HIDDEN = ("status_area_key", "area_sort")


def _allowed_hosts() -> list:
    return list(config.get_settings()["directions_allowed_hosts"])


_COORDS_SCHEMA = {"lat": v.Field(v.latitude()), "lng": v.Field(v.longitude())}
OWNERSHIP = ("government", "private", "co_operative", "defence")
CATEGORIES = ("BB", "BCSU")
# Change 002: local body and phone are optional; ownership, category and the
# NACO flag are new, optional fields. ``None`` clears an optional field.
OPTIONAL_FIELDS = ("phone", "local_body_id", "ownership", "category", "category_note", "naco_supported")
_FIELDS = {
    "name": v.Field(v.string(2, 200)),
    "address": v.Field(v.address()),
    "pin_code": v.Field(v.pin_code()),
    "phone": v.Field(v.indian_phone(), required=False, nullable=True),
    "district_id": v.Field(v.ref_id()),
    "taluk_id": v.Field(v.ref_id()),
    "local_body_id": v.Field(v.ref_id(), required=False, nullable=True),
    "ownership": v.Field(v.enum(OWNERSHIP), required=False, nullable=True),
    "category": v.Field(v.enum(CATEGORIES), required=False, nullable=True),
    "category_note": v.Field(v.string(3, 200), required=False, nullable=True),
    "naco_supported": v.Field(v.boolean(), required=False, nullable=True),
    "directions_url": v.Field(v.https_url(_allowed_hosts), required=False, nullable=True),
    "coords": v.Field(v.obj(_COORDS_SCHEMA), required=False, nullable=True),
}
_PLAIN_FIELDS = ("name", "address", "pin_code", "district_id", "taluk_id")
CREATE_SCHEMA = dict(_FIELDS)
UPDATE_SCHEMA = {
    "version": v.Field(v.integer(1)),
    **{k: v.Field(f.validator, required=False, nullable=f.nullable) for k, f in _FIELDS.items()},
    "authorisation_status": v.Field(v.enum(TRANSITIONS.keys()), required=False),
    "evidence_reference": v.Field(v.string(3, 300), required=False),
}


def _require_admin(account: Mapping[str, Any]) -> None:
    if account.get("role") not in ADMIN_ROLES:
        raise Forbidden()


def admin_view(centre: Mapping[str, Any]) -> dict:
    """Everything an administrator may see (index keys removed)."""
    return {k: val for k, val in centre.items() if k not in _ADMIN_HIDDEN}


def _check_area_and_pin(district_id: str, taluk_id: str, local_body_id: Optional[str], pin_code: str) -> None:
    reference_service.validate_area(district_id, taluk_id, local_body_id, local_body_required=False)
    reference_service.validate_pin_for_district(pin_code, district_id)


def _coords_item(coords: Mapping[str, Any], actor_id: str, timestamp: str) -> dict:
    return {"lat": coords["lat"], "lng": coords["lng"], "verified": True, "source": "admin_entered",
            "verified_by": actor_id, "verified_at": timestamp}


def get_for_admin(account: Mapping[str, Any], centre_id: str) -> dict:
    _require_admin(account)
    centre = centres.get_centre(centre_id)
    if centre is None:
        raise NotFound(NOT_FOUND_MESSAGE)
    return admin_view(centre)


def create_centre(account: Mapping[str, Any], body: Any, *, now: Optional[str] = None) -> dict:
    """Add a centre (status ``pending``). Returns the admin view."""
    _require_admin(account)
    data = v.validate(body, CREATE_SCHEMA)
    _check_area_and_pin(data["district_id"], data["taluk_id"], data.get("local_body_id"), data["pin_code"])
    timestamp = now or utc_timestamp()
    fields = {k: data[k] for k in _PLAIN_FIELDS}
    fields.update({k: data[k] for k in OPTIONAL_FIELDS if data.get(k) is not None})
    fields["authorisation_status"] = "pending"
    fields["created_by"] = account["user_id"]
    if data.get("directions_url"):
        fields["directions_url"] = data["directions_url"]
    if data.get("coords"):
        fields["coords"] = _coords_item(data["coords"], account["user_id"], timestamp)
    centre_id = new_uuid()
    item = centres.new_centre_item(centre_id, fields, now=timestamp)
    audit_op = audit_service.record_op(
        actor_id=account["user_id"], actor_role=account["role"], action="CENTRE_CREATED", category="centre",
        target_type="CENTRE", target_id=centre_id,
        details={"name": fields["name"], "district_id": fields["district_id"], "status": "pending",
                 "has_coordinates": "coords" in fields},
    )
    centres.create_centre(item, extra_ops=[audit_op])
    return admin_view(item)


def update_centre(account: Mapping[str, Any], centre_id: str, body: Any, *, now: Optional[str] = None) -> dict:
    """Change centre details and/or status (versioned). Returns the admin view."""
    _require_admin(account)
    data = v.validate(body, UPDATE_SCHEMA, partial=True)
    if "version" not in data:
        raise ValidationError(fields={"version": "This field is required."})
    current = centres.get_centre(centre_id)
    if current is None:
        raise NotFound(NOT_FOUND_MESSAGE)
    if current.get("version") != data["version"]:
        raise Conflict("This centre was changed elsewhere. Reload and try again.")

    timestamp = now or utc_timestamp()
    actor = account["user_id"]
    set_fields: Dict[str, Any] = {}
    remove: List[str] = []

    for key in _PLAIN_FIELDS:
        if key in data and data[key] != current.get(key):
            set_fields[key] = data[key]
    for key in OPTIONAL_FIELDS:
        if key not in data:
            continue
        if data[key] is None:
            if key in current:
                remove.append(key)
        elif data[key] != current.get(key):
            set_fields[key] = data[key]
    if "directions_url" in data:
        if data["directions_url"] is None:
            if "directions_url" in current:
                remove.append("directions_url")
        elif data["directions_url"] != current.get("directions_url"):
            set_fields["directions_url"] = data["directions_url"]
    if "coords" in data:
        if data["coords"] is None:
            if "coords" in current:
                remove.append("coords")
        else:
            old = current.get("coords") or {}
            if (old.get("lat"), old.get("lng")) != (data["coords"]["lat"], data["coords"]["lng"]) or not old.get("verified"):
                set_fields["coords"] = _coords_item(data["coords"], actor, timestamp)

    if any(k in set_fields for k in ("district_id", "taluk_id", "local_body_id", "pin_code")) \
            or "local_body_id" in remove:
        merged = {**current, **set_fields}
        local_body = None if "local_body_id" in remove else merged.get("local_body_id")
        _check_area_and_pin(merged["district_id"], merged["taluk_id"], local_body, merged["pin_code"])

    old_status = current.get("authorisation_status")
    new_status = data.get("authorisation_status", old_status)
    status_changed = new_status != old_status
    if status_changed:
        if new_status not in TRANSITIONS.get(old_status, set()):
            raise ValidationError(fields={"authorisation_status": f"A {old_status} centre cannot be changed to {new_status}."})
        set_fields["authorisation_status"] = new_status
        if new_status == "verified":
            if not data.get("evidence_reference"):
                raise ValidationError(fields={"evidence_reference": EVIDENCE_MESSAGE})
            set_fields.update({"evidence_reference": data["evidence_reference"], "verified_by": actor,
                               "verified_at": timestamp})
        elif old_status == "verified":
            remove.extend(k for k in ("verified_by", "verified_at") if k in current)
    elif "evidence_reference" in data:
        if old_status != "verified":
            raise ValidationError(fields={"evidence_reference": "Send the evidence reference when verifying the centre."})
        if data["evidence_reference"] != current.get("evidence_reference"):
            set_fields["evidence_reference"] = data["evidence_reference"]

    if not set_fields and not remove:
        return admin_view(current)  # nothing changed: no write, no audit event

    set_fields["updated_by"] = actor
    changed = sorted(k for k in set(set_fields) | set(remove) if k not in ("updated_by", "verified_by", "verified_at"))
    if status_changed:
        action, details = "CENTRE_STATUS_CHANGED", {"old": old_status, "new": new_status, "fields": changed}
        if new_status == "verified":
            details["evidence_reference"] = data["evidence_reference"]
    else:
        action, details = "CENTRE_UPDATED", {"fields": changed}
    audit_op = audit_service.record_op(
        actor_id=actor, actor_role=account["role"], action=action, category="centre",
        target_type="CENTRE", target_id=centre_id, details=details,
    )
    updated = centres.update_centre(
        centre_id, set_fields, expected_version=data["version"], current=current, remove_fields=remove,
        extra_ops=[audit_op], now=timestamp,
    )
    return admin_view(updated)


# --- Administrator list (task 11.5; design 9.2 ``GET /admin/centres``) -------
#
# ``status`` (default ``pending``, the review queue) plus an optional area
# filter (district -> taluk -> local body); 50 per page with signed page
# tokens bound to the query and the administrator (``audit_service``).
# Shows every status, including ones hidden from the public directory.

import hashlib as _hashlib  # noqa: E402

ADMIN_LIST_LIMIT = 50
ADMIN_LIST_SCHEMA = {
    "status": v.Field(v.enum(centres.STATUSES), required=False),
    "district_id": v.Field(v.ref_id(), required=False),
    "taluk_id": v.Field(v.ref_id(), required=False),
    "local_body_id": v.Field(v.ref_id(), required=False),
    "page_token": v.Field(v.string(10, 4096), required=False),
}


def list_for_admin(account: Mapping[str, Any], params: Mapping[str, Any], *, now: Optional[int] = None) -> dict:
    """Returns ``{"centres": [admin views], "next_page_token": str | None}``."""
    _require_admin(account)
    data = v.validate(dict(params or {}), ADMIN_LIST_SCHEMA)
    status = data.get("status", "pending")
    area = (data.get("district_id"), data.get("taluk_id"), data.get("local_body_id"))
    if area[2] and not area[1]:
        raise ValidationError(fields={"taluk_id": "Choose a taluk before choosing a local body."})
    if area[1] and not area[0]:
        raise ValidationError(fields={"district_id": "Choose a district before choosing a taluk."})
    fingerprint = _hashlib.sha256("|".join(["centres", status, *(a or "" for a in area)]).encode("utf-8")).hexdigest()
    start_key = None
    if data.get("page_token"):
        start_key = audit_service.read_page_token(data["page_token"], fingerprint=fingerprint,
                                                  user_id=account["user_id"], now=now)
    items, last_key = centres.list_by_status(status, district_id=area[0], taluk_id=area[1], local_body_id=area[2],
                                             limit=ADMIN_LIST_LIMIT, start_key=start_key)
    token = (audit_service.sign_page_token(last_key, fingerprint=fingerprint, user_id=account["user_id"], now=now)
             if last_key else None)
    return {"centres": [admin_view(i) for i in items], "next_page_token": token}

