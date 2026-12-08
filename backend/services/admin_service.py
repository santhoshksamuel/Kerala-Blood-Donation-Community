"""Administrator donor functions (design 7.3, 9.2; Req 17).

Task 11.1 (this part): find donors and view a donor's full record.
Tasks 11.2 and 11.3 add correction/moderation and verified coordinates.

``search_donors(account, params)``
    Either ``district_id`` (+ optional ``name_prefix``), sorted by name, from
    the ``by-district`` index; or ``mobile`` (exact match through the mobile
    hash). The list view never contains the address, mobile number, PIN,
    questionnaire, consents or coordinates (Req 17.6). District lists page
    with signed tokens (``audit_service.sign_page_token``). A lookup by mobile
    is audited (``DONOR_SEARCHED``, no number stored), because it reveals
    whether a number is registered.

``view_donor(account, donor_id)``
    The full record (profile, account status and role, willingness locations
    with coordinates, donations). Each view is audited as ``DONOR_VIEWED``
    *before* the record is returned; if the audit write fails, nothing is
    returned (Req 17.1).

Both require role ``admin`` or ``super_admin`` (second layer behind the
routes in task 11.6).
"""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Any, Dict, List, Mapping, Optional

from repositories import donations_repository as donations
from repositories import donor_locations_repository as locs
from repositories import donors_repository as donors
from repositories import users_repository as users
from services import audit_service, donor_service, identity
from utils import validation as v
from utils.dates import parse_iso_date, today_ist
from utils.errors import Forbidden, NotFound, ValidationError

ADMIN_ROLES = ("admin", "super_admin")
LIST_LIMIT = 25
DONOR_NOT_FOUND = "Donor not found."
LIST_FIELDS = ("donor_id", "full_name", "blood_group", "availability", "account_status", "suppression_until",
               "district_id", "taluk_id", "local_body_id")

SEARCH_SCHEMA = {
    "district_id": v.Field(v.ref_id(), required=False),
    "name_prefix": v.Field(v.string(1, 100), required=False),
    "mobile": v.Field(v.string(1, 32), required=False),
    "page_token": v.Field(v.string(10, 4096), required=False),
}


def require_admin(account: Mapping[str, Any]) -> None:
    if account.get("role") not in ADMIN_ROLES:
        raise Forbidden()


def list_view(item: Mapping[str, Any], today: Optional[date] = None) -> dict:
    """Donor list row (no address, mobile, PIN, questionnaire, consents or coordinates)."""
    row = {k: item.get(k) for k in LIST_FIELDS}
    until = row.pop("suppression_until")
    row["hidden_until"] = until if until and (today or today_ist()) < parse_iso_date(until) else None
    return row


def search_donors(account: Mapping[str, Any], params: Mapping[str, Any], *, now: Optional[int] = None,
                  today: Optional[date] = None) -> dict:
    """Returns ``{"donors": [...], "next_page_token": str | None}``."""
    require_admin(account)
    data = v.validate(dict(params or {}), SEARCH_SCHEMA)
    if bool(data.get("mobile")) == bool(data.get("district_id")):
        raise ValidationError("Search by district (and optional name) or by mobile number.",
                              fields={"district_id": "Choose a district, or search by mobile number instead."})
    if data.get("mobile"):
        if data.get("name_prefix") or data.get("page_token"):
            raise ValidationError(fields={"mobile": "Search by mobile number on its own."})
        return _search_by_mobile(account, data["mobile"], today=today)

    prefix = (data.get("name_prefix") or "").strip().lower()
    fingerprint = hashlib.sha256(f"donors|{data['district_id']}|{prefix}".encode("utf-8")).hexdigest()
    start_key = None
    if data.get("page_token"):
        start_key = audit_service.read_page_token(data["page_token"], fingerprint=fingerprint,
                                                  user_id=account["user_id"], now=now)
    items, last_key = donors.list_by_district(data["district_id"], name_prefix=prefix or None, limit=LIST_LIMIT,
                                              start_key=start_key)
    token = (audit_service.sign_page_token(last_key, fingerprint=fingerprint, user_id=account["user_id"], now=now)
             if last_key else None)
    return {"donors": [list_view(i, today) for i in items], "next_page_token": token}


def _search_by_mobile(account: Mapping[str, Any], mobile: str, *, today: Optional[date]) -> dict:
    try:
        mobile_e164 = v.normalise_mobile(mobile)
    except v.FieldError as exc:
        raise ValidationError(fields={"mobile": exc.message}) from None
    user_id = users.find_user_id_by_mobile_hash(identity.mobile_hash_for(mobile_e164))
    donor = donors.get_donor(user_id) if user_id else None
    audit_service.record(
        actor_id=account["user_id"], actor_role=account["role"], action="DONOR_SEARCHED", category="donor",
        target_type="DONOR", target_id=donor["donor_id"] if donor else "none",
        details={"mode": "mobile", "found": donor is not None},
    )
    return {"donors": [list_view(donor, today)] if donor else [], "next_page_token": None}


def _location_admin_view(item: Mapping[str, Any]) -> dict:
    town = item.get("town_id")
    out = {
        "location_key": item["location_key"],
        "district_id": item["district_id"], "taluk_id": item["taluk_id"], "local_body_id": item.get("local_body_id"),
        "town_id": None if town in (None, locs.NO_TOWN) else town,
        "label": item.get("area_label"),
        "coordinates": None,
    }
    if item.get("coords_verified_at"):
        out["coordinates"] = {"lat": item.get("lat"), "lng": item.get("lng"), "source": item.get("coords_source"),
                              "verified_by": item.get("coords_verified_by"), "verified_at": item.get("coords_verified_at")}
    return out


def view_donor(account: Mapping[str, Any], donor_id: str, *, today: Optional[date] = None) -> dict:
    """Full donor record for administrators. Audited before it is returned."""
    require_admin(account)
    if not isinstance(donor_id, str) or not donor_id or len(donor_id) > 64:
        raise NotFound(DONOR_NOT_FOUND)
    donor = donors.get_donor(donor_id)
    if donor is None:
        raise NotFound(DONOR_NOT_FOUND)
    user = users.get_user(donor_id) or {}
    locations = locs.list_for_donor(donor_id)
    history = donations.list_for_donor(donor_id)

    audit_service.record(  # must succeed before any data is returned
        actor_id=account["user_id"], actor_role=account["role"], action="DONOR_VIEWED", category="donor",
        target_type="DONOR", target_id=donor_id, details={"view": "full_record"},
    )
    view = donor_service.profile_view(donor, mobile=donor.get("mobile") or user.get("mobile"), locations=locations,
                                      donations=history, today=today)
    view.update({
        "donor_id": donor_id,
        "account": {"status": user.get("account_status"), "role": user.get("role"),
                    "created_at": user.get("created_at")},
        "willingness_locations": [_location_admin_view(l) for l in locations],
        "residence_coords": donor.get("residence_coords"),
        "privacy_notice": donor.get("privacy_notice"),
        "created_at": donor.get("created_at"),
        "updated_at": donor.get("updated_at"),
    })
    return view


# =============================================================================
# Correction and moderation (task 11.2; Req 17.2, 17.3, 4.9; A-13)
# =============================================================================
#
# ``correct_donor``: name, address, PIN, district/taluk/local body, blood
# group and questionnaire, with the same validation as the donor's own update
# (``donor_service.apply_profile_update``: area hierarchy, PIN-to-district,
# active blood group, questionnaire version, search-index re-keying on a
# blood-group change, residence coordinates marked unverified on an address
# change). Consent fields are rejected (A-13: administrators cannot give or
# withdraw consent for a donor), and so are availability and the privacy
# notice version, which are the donor's own choices. A reason is required.
# Audit: ``DONOR_CORRECTED``.
#
# ``set_donor_status``: ``suspended`` (from ``active``) or ``active``
# (reinstate, from ``suspended`` only; a deactivated account is the donor's
# decision, OD-12). One transaction updates the account (and bumps
# ``token_version``, so all the donor's tokens stop working), the donor's
# ``account_status`` copy (so search excludes the donor at once, design 6.4)
# and writes ``DONOR_SUSPENDED`` / ``DONOR_REINSTATED`` with the reason.
# Only donor accounts can be moderated here; staff accounts are managed by
# the super administrator (task 12.x). Nobody can change their own status.

from repositories import base  # noqa: E402
from utils.errors import Conflict  # noqa: E402

CORRECTABLE = ("full_name", "address", "pin_code", "district_id", "taluk_id", "local_body_id",
               "blood_group", "questionnaire")
NOT_FOR_ADMINS = {
    "listing_consent": "Only the donor can give or withdraw consent.",
    "contact_consent": "Only the donor can give or withdraw consent.",
    "privacy_notice_version": "Only the donor can accept a privacy notice.",
    "availability": "Only the donor can change their availability.",
}
REASON = v.Field(v.string(3, 300))
STATUS_SCHEMA = {"status": v.Field(v.enum(("suspended", "active"))), "reason": REASON, "version": v.Field(v.integer(1))}


def correct_donor(account: Mapping[str, Any], donor_id: str, body: Any, *, now: Optional[str] = None) -> dict:
    """Correct a donor's profile. Returns ``{"donor_id", "version", "fields"}``."""
    require_admin(account)
    if isinstance(body, Mapping):
        blocked = {k: msg for k, msg in NOT_FOR_ADMINS.items() if k in body}
        if blocked:
            raise ValidationError(fields=blocked)
    schema = {"version": donor_service.UPDATE_SCHEMA["version"], "reason": REASON,
              **{k: v.Field(donor_service.UPDATE_SCHEMA[k].validator, required=False,
                            nullable=donor_service.UPDATE_SCHEMA[k].nullable) for k in CORRECTABLE}}
    data = v.validate(body, schema)
    expected = data.pop("version")
    reason = data.pop("reason")
    if not data:
        raise ValidationError("Provide at least one field to change.")
    donor = donors.get_donor(donor_id) if isinstance(donor_id, str) and donor_id else None
    if donor is None:
        raise NotFound(DONOR_NOT_FOUND)
    if expected != donor.get("version"):
        raise Conflict("This donor record was changed elsewhere. Reload and try again.")
    changes = donor_service.apply_profile_update(
        donor, data, expected_version=expected, actor_id=account["user_id"], actor_role=account["role"],
        action="DONOR_CORRECTED", extra_details={"reason": reason}, now=now,
    )
    fields = sorted(k for k in changes if k != "residence_coords")
    return {"donor_id": donor_id, "version": expected + 1 if changes else expected, "fields": fields}


def set_donor_status(account: Mapping[str, Any], donor_id: str, body: Any, *, now: Optional[str] = None) -> dict:
    """Suspend or reinstate a donor account. Returns ``{"donor_id", "account_status", "version"}``."""
    from utils.dates import utc_timestamp

    require_admin(account)
    data = v.validate(body, STATUS_SCHEMA)
    if donor_id == account["user_id"]:
        raise Forbidden("You cannot change the status of your own account.")
    donor = donors.get_donor(donor_id) if isinstance(donor_id, str) and donor_id else None
    user = users.get_user(donor_id) if donor else None
    if donor is None or user is None:
        raise NotFound(DONOR_NOT_FOUND)
    if user.get("role") != "donor":
        raise Forbidden("Staff accounts are managed by a super administrator.")
    if data["version"] != donor.get("version"):
        raise Conflict("This donor record was changed elsewhere. Reload and try again.")
    current, target = user.get("account_status"), data["status"]
    allowed_from = {"suspended": "active", "active": "suspended"}[target]
    if current != allowed_from:
        raise ValidationError(fields={"status": f"A {current} account cannot be changed to {target}."})

    timestamp = now or utc_timestamp()
    action = "DONOR_SUSPENDED" if target == "suspended" else "DONOR_REINSTATED"
    ops = [
        users.status_update_op(donor_id, target, now=timestamp),
        donors.update_op(donor_id, {"account_status": target}, expected_version=data["version"], now=timestamp),
        audit_service.record_op(
            actor_id=account["user_id"], actor_role=account["role"], action=action, category="donor",
            target_type="DONOR", target_id=donor_id,
            details={"old": current, "new": target, "reason": data["reason"]},
        ),
    ]
    try:
        base.transact_write(ops)
    except base.ConditionFailed:
        donors.raise_for_failed_version(donor_id)
    return {"donor_id": donor_id, "account_status": target, "version": data["version"] + 1}


# =============================================================================
# PIN reset (Change 001; design 14.3; Req 17.8)
# =============================================================================
#
# A donor who forgot their PIN asks an administrator, who checks the person's
# identity outside the system and sets a new PIN. One transaction replaces the
# hash, bumps ``token_version`` (ends every session of the donor) and writes
# ``DONOR_PIN_RESET`` with the reason. The PIN is never stored, logged or
# returned. Staff accounts cannot be reset here.

def reset_pin(account: Mapping[str, Any], donor_id: str, body: Any, *, now: Optional[str] = None) -> dict:
    """Set a new PIN for a donor. Returns ``{"donor_id", "pin_set": True}``."""
    from utils import pin as pins
    from utils.dates import utc_timestamp

    require_admin(account)
    data = v.validate(body, {"pin": v.Field(pins.pin_field()), "reason": REASON})
    if donor_id == account["user_id"]:
        raise Forbidden("You cannot change your own account.")
    user = users.get_user(donor_id) if isinstance(donor_id, str) and donor_id else None
    if user is None or donors.get_donor(donor_id) is None:
        raise NotFound(DONOR_NOT_FOUND)
    if user.get("role") != "donor":
        raise Forbidden("Staff accounts are managed separately.")
    timestamp = now or utc_timestamp()
    pin_fields = pins.hash_pin(data.pop("pin"), identity.mobile_pepper())
    ops = [
        users.set_pin_op(donor_id, pin_fields, now=timestamp),
        audit_service.record_op(
            actor_id=account["user_id"], actor_role=account["role"], action="DONOR_PIN_RESET", category="donor",
            target_type="DONOR", target_id=donor_id, details={"reason": data["reason"]},
        ),
    ]
    base.transact_write(ops)
    return {"donor_id": donor_id, "pin_set": True}


# =============================================================================
# Permanent deletion (Change 003; design 15; Req 17.9, 4.10)
# =============================================================================
#
# ``delete_donor(account, donor_id, {"reason", "confirm": "DELETE"})``
#   1. delete every willingness location (the donor leaves search first);
#   2. delete every donation, at most ``DELETE_BATCH`` per transaction;
#   3. one transaction: the donor profile, the account (only while its role is
#      ``donor``), the mobile guard (only if it belongs to this account) and
#      the ``DONOR_DELETED`` audit event.
# A failed step stops the request; calling it again finishes the rest, because
# steps 1-2 use unconditional deletes. Audit events are never touched (Req
# 19.4). The donor's old tokens stop working at once: ``utils.rbac`` and
# ``auth_service.refresh`` refuse an account that no longer exists.

DELETE_BATCH = 90
DELETE_CONFIRMATION = "DELETE"
DELETE_SCHEMA = {"reason": REASON, "confirm": v.Field(v.string(1, 20))}


def _delete_in_batches(logical: str, keys: List[dict]) -> None:
    for start in range(0, len(keys), DELETE_BATCH):
        base.transact_write([base.delete_op(logical, key) for key in keys[start:start + DELETE_BATCH]])


def delete_donor(account: Mapping[str, Any], donor_id: str, body: Any) -> dict:
    """Permanently delete a donor. Returns ``{"donor_id", "deleted": True}``."""
    require_admin(account)
    data = v.validate(body, DELETE_SCHEMA)
    if data["confirm"] != DELETE_CONFIRMATION:
        raise ValidationError(fields={"confirm": f"Type {DELETE_CONFIRMATION} to confirm."})
    if not isinstance(donor_id, str) or not donor_id or len(donor_id) > 64:
        raise NotFound(DONOR_NOT_FOUND)
    if donor_id == account["user_id"]:
        raise Forbidden("You cannot delete your own account.")
    user = users.get_user(donor_id)
    donor = donors.get_donor(donor_id)
    if user is None and donor is None:
        raise NotFound(DONOR_NOT_FOUND)
    if user is not None and user.get("role") != "donor":
        raise Forbidden("Only donor accounts can be deleted.")

    # 1. Search entries first, so the donor is no longer listed even if a later step fails.
    location_keys = [{"donor_id": donor_id, "location_key": i["location_key"]} for i in locs.list_for_donor(donor_id)]
    _delete_in_batches(locs.LOGICAL, location_keys)

    # 2. Donation history (read until empty; list_for_donor returns at most 200 at a time).
    donations_deleted = 0
    while True:
        batch = donations.list_for_donor(donor_id)
        if not batch:
            break
        _delete_in_batches(donations.TABLE, [{"donor_id": donor_id, "donation_sk": d["donation_sk"]} for d in batch])
        donations_deleted += len(batch)

    # 3. Profile, account, mobile guard and the audit event together.
    ops: List[dict] = [base.delete_op(donors.TABLE, {"donor_id": donor_id})]
    if user is not None:
        ops.extend(users.delete_donor_account_ops(user))
    ops.append(audit_service.record_op(
        actor_id=account["user_id"], actor_role=account["role"], action="DONOR_DELETED", category="donor",
        target_type="DONOR", target_id=donor_id,
        details={"reason": data["reason"], "locations_deleted": len(location_keys),
                 "donations_deleted": donations_deleted},
    ))
    try:
        base.transact_write(ops)
    except base.ConditionFailed:
        raise Conflict("This account changed while it was being deleted. Reload and try again.") from None
    return {"donor_id": donor_id, "deleted": True}


# =============================================================================
# Verified coordinates (task 11.3; design 5.5; Req 9.8, 17.2; AD-001, AD-002)
# =============================================================================
#
# ``set_coordinates(account, donor_id, body)`` with
#   ``{"version", "target": "location", "location_key", "coordinates": {"lat", "lng"} | null, "source"}``
#   ``{"version", "target": "residence", "coordinates": {...} | null, "source"}``
#
# - ``coordinates`` must be inside the Kerala box (lat 8-13, lng 74.5-77.5);
#   ``null`` clears them. ``source`` (how the administrator verified them,
#   3-100 characters, pending AD-001) is required when setting.
# - Willingness location: the item gets ``lat``/``lng``, ``coords_source``,
#   ``coords_verified_by``/``_at`` and recomputed ``geo3_key``/``geo4_key``;
#   clearing removes all of them, so the location leaves the radius index.
#   The location write, a donor version bump (so a concurrent change of the
#   donor's locations fails cleanly) and the audit event are one transaction.
# - Residence coordinates only when the ``allow_residence_coordinates``
#   setting is on (AD-002, default off); otherwise 403.
# - Audit ``COORDINATES_SET`` / ``COORDINATES_CLEARED`` (target, location
#   key, source; never the coordinates themselves).

from services import willingness_service  # noqa: E402
from utils import config  # noqa: E402

COORDS_SCHEMA = {
    "version": v.Field(v.integer(1)),
    "target": v.Field(v.enum(("location", "residence"))),
    "location_key": v.Field(v.string(5, 300), required=False),
    "coordinates": v.Field(v.obj({"lat": v.Field(v.latitude()), "lng": v.Field(v.longitude())}), nullable=True),
    "source": v.Field(v.string(3, 100), required=False),
}


def set_coordinates(account: Mapping[str, Any], donor_id: str, body: Any, *, now: Optional[str] = None) -> dict:
    """Set or clear administrator-verified coordinates. Returns ``{"donor_id", "version", "target", ...}``."""
    from utils.dates import utc_timestamp

    require_admin(account)
    data = v.validate(body, COORDS_SCHEMA)
    coords = data["coordinates"]
    if coords is not None and not data.get("source"):
        raise ValidationError(fields={"source": "Say how the coordinates were verified."})
    if coords is None and data.get("source"):
        raise ValidationError(fields={"source": "Do not send a source when clearing coordinates."})
    if data["target"] == "location" and not data.get("location_key"):
        raise ValidationError(fields={"location_key": "Choose the willingness location."})
    if data["target"] == "residence" and data.get("location_key"):
        raise ValidationError(fields={"location_key": "Residence coordinates do not use a location."})

    donor = donors.get_donor(donor_id) if isinstance(donor_id, str) and donor_id else None
    if donor is None:
        raise NotFound(DONOR_NOT_FOUND)
    if data["version"] != donor.get("version"):
        raise Conflict("This donor record was changed elsewhere. Reload and try again.")

    timestamp = now or utc_timestamp()
    actor = account["user_id"]
    action = "COORDINATES_SET" if coords is not None else "COORDINATES_CLEARED"
    details: Dict[str, Any] = {"target": data["target"]}
    if coords is not None:
        details["source"] = data["source"]

    if data["target"] == "residence":
        if not config.get_settings()["allow_residence_coordinates"]:
            raise Forbidden("Residence coordinates are not enabled (AD-002).")
        ops = [
            donors.update_op(
                donor_id,
                {"residence_coords": {"lat": coords["lat"], "lng": coords["lng"], "verified": True,
                                      "source": data["source"], "verified_by": actor, "verified_at": timestamp}}
                if coords is not None else {},
                expected_version=data["version"],
                remove_fields=[] if coords is not None or "residence_coords" not in donor else ["residence_coords"],
                now=timestamp),
        ]
        result: Dict[str, Any] = {"donor_id": donor_id, "target": "residence"}
    else:
        key = data["location_key"]
        current = next((i for i in locs.list_for_donor(donor_id) if i.get("location_key") == key), None)
        if current is None:
            raise NotFound("The willingness location was not found.")
        if coords is not None:
            item = willingness_service.with_verified_coordinates(
                current, donor["blood_group"], lat=coords["lat"], lng=coords["lng"], source=data["source"],
                verified_by=actor, verified_at=timestamp)
        else:
            item = willingness_service.without_coordinates(current)
        details["location_key"] = key
        ops = [
            base.put_op(locs.LOGICAL, item, condition="attribute_exists(location_key)"),
            donors.version_bump_op(donor_id, expected_version=data["version"], now=timestamp),
        ]
        result = {"donor_id": donor_id, "target": "location", "location_key": key,
                  "radius_searchable": "geo4_key" in item}

    ops.append(audit_service.record_op(
        actor_id=actor, actor_role=account["role"], action=action, category="donor",
        target_type="DONOR", target_id=donor_id, details=details,
    ))
    try:
        base.transact_write(ops)
    except base.ConditionFailed:
        donors.raise_for_failed_version(donor_id)
    result["version"] = data["version"] + 1
    return result

