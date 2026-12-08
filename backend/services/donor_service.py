"""Donor profiles (design 6.1, 6.4, 9.2; Req 2, 4, 5, 7).

Task 5.3, changed by Change 001: ``register_public`` for ``POST /donors``
(no sign-in; mobile number and PIN in the body).
Shared by later tasks: ``profile_view`` (the ``GET /donors/me`` shape),
``is_searchable`` (design 6.4, also used by search, task 8.1).

Creation rules:

- One account and one donor profile per mobile number (Req 2.7).
  ``donor_id`` = ``user_id``.
- The mobile number and a 4-6 digit PIN come from the body (Change 001);
  the number is not verified.
- Coordinates are never accepted from the donor (Req 2.9).
- The privacy notice must be accepted (``privacy_notice_accepted: true`` and
  the notice version shown, Req 2.6).
- Listing and contact consent are separate booleans; both may be false
  (the donor is then simply not searchable, A-02).
- Every field problem is reported in one response (Req 2.5).
- Profile, willingness locations and the ``DONOR_CREATED`` audit event are
  written in one transaction.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Mapping, Optional

from repositories import base, donor_locations_repository as locs, donors_repository as donors
from services import audit_service, reference_service, willingness_service
from utils import validation as v
from utils.dates import parse_iso_date, today_ist, utc_timestamp
from utils.errors import Conflict, ValidationError

AVAILABILITY = ("available", "unavailable")

CREATE_SCHEMA = {
    "full_name": v.Field(v.full_name()),
    "address": v.Field(v.address()),
    "pin_code": v.Field(v.pin_code()),
    "district_id": v.Field(v.ref_id()),
    "taluk_id": v.Field(v.ref_id()),
    "local_body_id": v.Field(v.ref_id(), required=False, nullable=True),   # optional (Change 004)
    "blood_group": v.Field(v.ref_id()),
    "questionnaire": v.Field(lambda x: x),          # checked against the active version below
    "willingness_locations": v.Field(lambda x: x),  # checked by willingness_service below
    "privacy_notice_accepted": v.Field(v.boolean()),
    "privacy_notice_version": v.Field(v.string(1, 40)),
    "listing_consent": v.Field(v.boolean()),
    "contact_consent": v.Field(v.boolean()),
    "availability": v.Field(v.enum(AVAILABILITY), required=False),
}


# --- Shared helpers ----------------------------------------------------------

def _collect(errors: Dict[str, str], fn, *args, **kwargs) -> Any:
    """Run a validator, adding its field errors to ``errors`` instead of raising."""
    try:
        return fn(*args, **kwargs)
    except ValidationError as exc:
        errors.update(exc.fields or {"": exc.message})
        return None


def is_searchable(donor: Mapping[str, Any], today: Optional[date] = None) -> bool:
    """Design 6.4 / BR-001, BR-003, BR-011: may this donor appear in search today?"""
    today = today or today_ist()
    if donor.get("account_status") != "active" or donor.get("availability") != "available":
        return False
    if not (donor.get("listing_consent") or {}).get("granted") or not (donor.get("contact_consent") or {}).get("granted"):
        return False
    until = donor.get("suppression_until")
    if until and today < parse_iso_date(until):
        return False
    return True


def not_listed_reasons(donor: Mapping[str, Any], today: Optional[date] = None) -> List[str]:
    """Why a donor is not searchable (shown to the donor on the dashboard)."""
    today = today or today_ist()
    reasons = []
    if donor.get("account_status") != "active":
        reasons.append("account_inactive")
    if donor.get("availability") != "available":
        reasons.append("unavailable")
    if not (donor.get("listing_consent") or {}).get("granted"):
        reasons.append("no_listing_consent")
    if not (donor.get("contact_consent") or {}).get("granted"):
        reasons.append("no_contact_consent")
    until = donor.get("suppression_until")
    if until and today < parse_iso_date(until):
        reasons.append("recent_donation")
    return reasons


def profile_view(
    donor: Mapping[str, Any],
    *,
    mobile: str,
    locations: List[Mapping[str, Any]],
    donations: List[Mapping[str, Any]] = (),
    today: Optional[date] = None,
) -> dict:
    """The donor's own view of their profile (``GET /donors/me``, design 9.2)."""
    today = today or today_ist()
    names = reference_service.validate_area(
        donor["district_id"], donor["taluk_id"], donor.get("local_body_id"), allow_inactive=True, raise_errors=False,
        local_body_required=False,
    )
    if "errors" in names:
        names = {}
    try:
        bg_label = reference_service.validate_blood_group(donor["blood_group"], allow_inactive=True)
    except ValidationError:
        bg_label = donor["blood_group"]
    until = donor.get("suppression_until")
    hidden_until = until if until and today < parse_iso_date(until) else None
    consent = lambda c: {"granted": bool((c or {}).get("granted")), "at": (c or {}).get("at")}
    return {
        "full_name": donor["full_name"],
        "mobile": mobile,
        "address": donor.get("address"),
        "pin_code": donor.get("pin_code"),
        "district": {"id": donor["district_id"], "name": names.get("district")},
        "taluk": {"id": donor["taluk_id"], "name": names.get("taluk")},
        "local_body": ({"id": donor["local_body_id"], "name": names.get("local_body")}
                       if donor.get("local_body_id") else None),
        "blood_group": {"code": donor["blood_group"], "label": bg_label},
        "questionnaire": donor.get("questionnaire") or {"version": 0, "answers": {}},
        "availability": donor.get("availability"),
        "account_status": donor.get("account_status"),
        "listing_consent": consent(donor.get("listing_consent")),
        "contact_consent": consent(donor.get("contact_consent")),
        "coordinates_verified": bool((donor.get("residence_coords") or {}).get("verified")),
        "searchable": is_searchable(donor, today),
        "not_listed_reasons": not_listed_reasons(donor, today),
        "hidden_until": hidden_until,
        "willingness_locations": [
            {"district_id": l["district_id"], "taluk_id": l["taluk_id"], "local_body_id": l.get("local_body_id"),
             "town_id": None if l.get("town_id") in (None, locs.NO_TOWN) else l["town_id"],
             "label": l.get("area_label"), "coordinates_verified": bool(l.get("coords_verified_at"))}
            for l in locations
        ],
        "donations": [
            {"donation_id": d["donation_id"], "donation_date": d["donation_date"], "source": d["source"],
             "suppression_until": d["suppression_until"], "status": d["status"]}
            for d in donations
        ],
        "version": donor.get("version"),
    }


# --- Create (task 5.3) ---------------------------------------------------------

def _consent(granted: bool, now: str, notice_version: str) -> dict:
    return {"granted": bool(granted), "at": now, "notice_version": notice_version}


# --- Public registration (Change 001; design 14.3; Req 2 C001, 2.10, 2.11) ---------
#
# ``POST /donors`` needs no sign-in. The body is the profile (CREATE_SCHEMA)
# plus ``mobile`` and ``pin``. The mobile number is NOT verified (accepted
# risk, change-001 section 2). One transaction writes the account (with the
# PIN hash), the mobile guard item, the profile, the willingness locations
# and the ACCOUNT_CREATED and DONOR_CREATED audit events, so a number can never
# end up with an account but no profile, or two accounts. The response holds
# the profile and donor tokens, so the donor goes straight to the dashboard.

REGISTER_FIELDS = {"mobile": v.Field(v.string(1, 32)), "pin": v.Field(lambda x: x)}
ALREADY_REGISTERED_MESSAGE = "This number is already registered. Use Edit my details to change it."


def _validate_profile_fields(body: Any, errors: Dict[str, str]) -> tuple:
    """Validate the profile part of a registration. Returns ``(data, questionnaire, locations)``."""
    data = _collect(errors, v.validate, body, CREATE_SCHEMA) or {}
    questionnaire = locations = None
    if data:
        if data.get("privacy_notice_accepted") is not True:
            errors["privacy_notice_accepted"] = "Please accept the privacy notice to continue."
        _collect(errors, reference_service.validate_area, data["district_id"], data["taluk_id"],
                 data.get("local_body_id") or None, local_body_required=False)
        _collect(errors, reference_service.validate_blood_group, data["blood_group"])
        if "district_id" not in errors:
            _collect(errors, reference_service.validate_pin_for_district, data["pin_code"], data["district_id"])
        questionnaire = _collect(errors, reference_service.validate_questionnaire, data["questionnaire"])
        locations = _collect(errors, willingness_service.validate_locations, data["willingness_locations"])
    return data, questionnaire, locations


def register_public(body: Any, source_ip: Optional[str], *, now: int) -> dict:
    """``POST /donors``: create an account and donor profile without sign-in.

    Returns ``{"profile", "access_token", "refresh_token", "expires_in", "role"}``.
    Raises ``ValidationError`` (every field problem at once), ``Conflict``
    (number already registered) or ``RateLimited`` (per-IP limit).
    """
    from repositories import users_repository as users
    from services import auth_service, identity, rate_limiter
    from utils import pin as pins

    rate_limiter.check_register(source_ip, now=now)
    if not isinstance(body, Mapping):
        raise ValidationError(fields={"": "Must be an object."})

    errors: Dict[str, str] = {}
    profile_body = {k: val for k, val in body.items() if k not in REGISTER_FIELDS}
    mobile = pin = None
    if "mobile" not in body or body.get("mobile") in (None, ""):
        errors["mobile"] = v.REQUIRED_MESSAGE
    else:
        mobile = _collect(errors, identity.normalise, body["mobile"])
    if "pin" not in body or body.get("pin") in (None, ""):
        errors["pin"] = v.REQUIRED_MESSAGE
    else:
        try:
            pin = pins.validate_pin(body["pin"])
        except v.FieldError as exc:
            errors["pin"] = exc.message
    data, questionnaire, locations = _validate_profile_fields(profile_body, errors)
    if errors:
        raise ValidationError(fields=errors)

    mobile_hash = identity.mobile_hash_for(mobile)
    if users.find_user_id_by_mobile_hash(mobile_hash):
        raise Conflict(ALREADY_REGISTERED_MESSAGE)

    timestamp = utc_timestamp()
    account = users.new_account_item(mobile, mobile_hash, "donor", now=timestamp,
                                     pin_fields=pins.hash_pin(pin, identity.mobile_pepper()))
    pin = None  # drop the plaintext reference
    user_id = account["user_id"]
    notice = data["privacy_notice_version"]
    profile = donors.new_donor_item(user_id, {
        "mobile": mobile,
        "full_name": data["full_name"],
        "address": data["address"],
        "pin_code": data["pin_code"],
        "district_id": data["district_id"],
        "taluk_id": data["taluk_id"],
        **({"local_body_id": data["local_body_id"]} if data.get("local_body_id") else {}),
        "blood_group": data["blood_group"],
        "questionnaire": questionnaire,
        "availability": data.get("availability", "available"),
        "account_status": "active",
        "listing_consent": _consent(data["listing_consent"], timestamp, notice),
        "contact_consent": _consent(data["contact_consent"], timestamp, notice),
        "privacy_notice": {"version": notice, "accepted_at": timestamp},
    }, now=timestamp)
    items = willingness_service.build_items(user_id, data["blood_group"], locations)
    ops = users.create_account_ops(account) + [
        audit_service.record_op(
            actor_id=user_id, actor_role="donor", action="ACCOUNT_CREATED", category="security",
            target_type="USER", target_id=user_id, details={"role": "donor", "method": "public_registration"},
        ),
        donors.create_op(profile),
        *locs.put_ops(user_id, items),
        audit_service.record_op(
            actor_id=user_id, actor_role="donor", action="DONOR_CREATED", category="donor",
            target_type="DONOR", target_id=user_id,
            details={"blood_group": data["blood_group"], "district_id": data["district_id"],
                     "listing_consent": data["listing_consent"], "contact_consent": data["contact_consent"],
                     "privacy_notice_version": notice, "willingness_count": len(items)},
        ),
    ]
    try:
        base.transact_write(ops)
    except base.ConditionFailed:
        # The same number was registered at the same moment.
        raise Conflict(ALREADY_REGISTERED_MESSAGE) from None
    tokens = auth_service.issue_tokens(account, now=now)
    view = profile_view(profile, mobile=mobile, locations=items, donations=[])
    return {"profile": view, **tokens}


# --- Read and update own profile (task 5.4; Req 4.1-4.5, 4.7, 7.3-7.6) ---------

NO_PROFILE_MESSAGE = "You have not created a donor profile yet."

UPDATE_SCHEMA = {
    "version": v.Field(v.integer(1)),
    "full_name": v.Field(v.full_name(), required=False),
    "address": v.Field(v.address(), required=False),
    "pin_code": v.Field(v.pin_code(), required=False),
    "district_id": v.Field(v.ref_id(), required=False),
    "taluk_id": v.Field(v.ref_id(), required=False),
    "local_body_id": v.Field(v.ref_id(), required=False, nullable=True),   # null clears it (Change 004)
    "blood_group": v.Field(v.ref_id(), required=False),
    "questionnaire": v.Field(lambda x: x, required=False),
    "availability": v.Field(v.enum(AVAILABILITY), required=False),
    "listing_consent": v.Field(v.boolean(), required=False),
    "contact_consent": v.Field(v.boolean(), required=False),
    "privacy_notice_version": v.Field(v.string(1, 40), required=False),
}
AREA_FIELDS = ("district_id", "taluk_id", "local_body_id")
LOCATION_SENSITIVE = ("address", "pin_code") + AREA_FIELDS


def _require_profile(user_id: str) -> dict:
    from utils.errors import NotFound

    donor = donors.get_donor(user_id)
    if donor is None:
        raise NotFound(NO_PROFILE_MESSAGE)
    return donor


def get_own_profile(account: Mapping[str, Any], *, today: Optional[date] = None) -> dict:
    """``GET /donors/me``: only the caller's own profile (Req 4.1, 4.8)."""
    from repositories import donations_repository

    donor = _require_profile(account["user_id"])
    return profile_view(
        donor,
        mobile=account["mobile"],
        locations=locs.list_for_donor(account["user_id"]),
        donations=donations_repository.list_for_donor(account["user_id"]),
        today=today,
    )


def update_own_profile(account: Mapping[str, Any], body: Any, *, now: Optional[str] = None,
                       today: Optional[date] = None) -> dict:
    """``PUT /donors/me``: partial, versioned update of the caller's own profile."""
    user_id = account["user_id"]
    donor = _require_profile(user_id)
    data = v.validate(body, UPDATE_SCHEMA)
    expected = data.pop("version")
    if not data:
        raise ValidationError("Provide at least one field to change.")
    if expected != donor.get("version"):
        raise Conflict("Your profile was changed elsewhere. Reload and try again.")
    apply_profile_update(donor, data, expected_version=expected, actor_id=user_id,
                         actor_role=account.get("role", "donor"), now=now)
    return get_own_profile(account, today=today)


def apply_profile_update(
    donor: Mapping[str, Any],
    data: Dict[str, Any],
    *,
    expected_version: int,
    actor_id: str,
    actor_role: str,
    action: str = "DONOR_UPDATED",
    extra_details: Optional[Mapping[str, Any]] = None,
    now: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate and write a profile change (shared by donors and administrators, task 11.2).

    ``data`` holds already shape-validated fields (no ``version``). Returns
    the changes written; an empty dict means nothing changed and nothing was
    written. Raises ``ValidationError`` with every field error, ``Conflict``
    on a stale version.
    """
    user_id = donor["donor_id"]
    role = actor_role
    expected = expected_version
    timestamp = now or utc_timestamp()
    notice = data.pop("privacy_notice_version", None) or (donor.get("privacy_notice") or {}).get("version") or "unknown"
    errors: Dict[str, str] = {}
    changes: Dict[str, Any] = {}

    for name in ("full_name", "address", "pin_code", "availability"):
        if name in data and data[name] != donor.get(name):
            changes[name] = data[name]

    # The local body is optional (Change 004): ``null`` clears it, which removes the stored attribute.
    merged_area = {f: (data[f] if f in data else donor.get(f)) or None for f in AREA_FIELDS}
    area_changed = any(merged_area[f] != (donor.get(f) or None) for f in AREA_FIELDS)
    removed: List[str] = []
    if area_changed:
        _collect(errors, reference_service.validate_area, *(merged_area[f] for f in AREA_FIELDS),
                 local_body_required=False)
        for f in AREA_FIELDS:
            if merged_area[f] != (donor.get(f) or None):
                if merged_area[f] is None:
                    removed.append(f)
                else:
                    changes[f] = merged_area[f]
    if ("pin_code" in changes or area_changed) and "district_id" not in errors:
        _collect(errors, reference_service.validate_pin_for_district,
                 changes.get("pin_code", donor["pin_code"]), merged_area["district_id"])

    new_bg = data.get("blood_group")
    bg_changed = new_bg is not None and new_bg != donor["blood_group"]
    if bg_changed:
        _collect(errors, reference_service.validate_blood_group, new_bg)
        changes["blood_group"] = new_bg

    if "questionnaire" in data:
        cleaned = _collect(errors, reference_service.validate_questionnaire, data["questionnaire"])
        if cleaned is not None and cleaned != donor.get("questionnaire"):
            changes["questionnaire"] = cleaned

    consent_events = []
    for name in ("listing_consent", "contact_consent"):
        if name in data and bool(data[name]) != bool((donor.get(name) or {}).get("granted")):
            changes[name] = _consent(data[name], timestamp, notice)
            consent_events.append((name, bool(data[name])))
    if errors:
        raise ValidationError(fields=errors)
    if not changes and not removed:
        return {}

    # Req 4.4: a changed address or area means existing residence coordinates
    # may no longer be right; keep them but mark them unverified.
    if any(f in changes or f in removed for f in LOCATION_SENSITIVE) and (donor.get("residence_coords") or {}).get("verified"):
        changes["residence_coords"] = {**donor["residence_coords"], "verified": False, "unverified_at": timestamp}

    audit_ops = [audit_service.record_op(
        actor_id=actor_id, actor_role=role, action=action, category="donor",
        target_type="DONOR", target_id=user_id,
        details={
            "fields": sorted(k for k in set(changes) | set(removed)
                             if k not in ("listing_consent", "contact_consent", "residence_coords")),
            **({"blood_group": {"old": donor["blood_group"], "new": new_bg}} if bg_changed else {}),
            **({"availability": {"old": donor.get("availability"), "new": changes["availability"]}}
               if "availability" in changes else {}),
            **({"residence_coordinates_unverified": True} if "residence_coords" in changes else {}),
            **dict(extra_details or {}),
        },
    )]
    for name, granted in consent_events:
        audit_ops.append(audit_service.record_op(
            actor_id=actor_id, actor_role=role, action="CONSENT_CHANGED", category="donor",
            target_type="DONOR", target_id=user_id,
            details={"consent": name, "granted": granted, "notice_version": notice},
        ))

    if bg_changed:
        # Blood group is part of every search-index key: re-key all locations
        # in the same transaction as the profile change (search never sees a mix).
        rekeyed = willingness_service.rekey_for_blood_group(locs.list_for_donor(user_id), new_bg)
        locs.replace_locations(user_id, rekeyed, expected_version=expected, donor_set_fields=changes,
                               donor_remove_fields=removed, extra_ops=audit_ops, now=timestamp)
    else:
        try:
            base.transact_write([donors.update_op(user_id, changes, expected_version=expected,
                                                  remove_fields=removed, now=timestamp)] + audit_ops)
        except base.ConditionFailed:
            donors.raise_for_failed_version(user_id)
    return {**changes, **{f: None for f in removed}}


# --- Deactivate own account (task 5.5; Req 4.6, 4.9, 4.10, BR-011) -------------

DEACTIVATE_SCHEMA = {"confirm": v.Field(v.boolean())}


def deactivate_own_account(account: Mapping[str, Any], body: Any, *, now: Optional[str] = None) -> None:
    """Deactivate the caller's account. Requires ``{"confirm": true}``.

    In one transaction:
    - account status ``deactivated`` and token version bumped, so every access
      and refresh token stops working at once (``utils.rbac``, ``auth_service.refresh``);
    - the donor record's ``account_status`` copy set to ``deactivated``, which
      removes the donor from search immediately (design 6.4);
    - ``ACCOUNT_DEACTIVATED`` audit event.

    The profile, locations and donation history are kept (Req 4.6); there is
    no hard deletion until the erasure policy is approved (AD-013, OD-12).
    """
    from repositories import users_repository as users

    user_id = account["user_id"]
    data = v.validate(body, DEACTIVATE_SCHEMA)
    if data["confirm"] is not True:
        raise ValidationError(fields={"confirm": "Confirm that you want to deactivate your account."})
    donor = _require_profile(user_id)
    timestamp = now or utc_timestamp()
    ops = [
        users.status_update_op(user_id, "deactivated", now=timestamp),
        donors.update_op(user_id, {"account_status": "deactivated"}, expected_version=donor["version"], now=timestamp),
        audit_service.record_op(
            actor_id=user_id, actor_role=account.get("role", "donor"), action="ACCOUNT_DEACTIVATED",
            category="donor", target_type="DONOR", target_id=user_id, details={"by": "self"},
        ),
    ]
    try:
        base.transact_write(ops)
    except base.ConditionFailed:
        donors.raise_for_failed_version(user_id)
