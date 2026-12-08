"""Donations and the three-calendar-month cooldown (design 6.3; Req 12, 13).

Rules:

- ``donation_date`` is an IST calendar date and may not be after today (IST).
  There is no lower bound until OD-13 is decided.
- ``suppression_until = add_calendar_months(donation_date, 3)``, clamped to
  the month end (30 Nov -> 28/29 Feb). Never a fixed 90 days (Req 13.2).
- The donor's ``suppression_until`` is the latest end date across all
  non-voided donations (Req 13.5). It is written in the same transaction as
  the donation, with the donor's version as an optimistic lock. If another
  write changed the profile in between, the work is redone once with fresh
  data.
- A donor is hidden from search while ``today_ist < suppression_until`` and
  searchable again on the end date itself (A-09; ``donor_service.is_searchable``).
- Self-reported donations take effect immediately (A-07, pending AD-006).
- Donors cannot edit or delete donations after submitting them (A-06);
  corrections are an administrator function (task 9.2).
- Every creation is audited (``DONATION_RECORDED``) in the same transaction.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Iterable, Mapping, Optional

from repositories import donations_repository as donations, donors_repository as donors
from services import audit_service
from utils import validation as v
from utils.dates import add_calendar_months, format_iso_date, today_ist, utc_timestamp
from utils.crypto import new_uuid
from utils.errors import Conflict, NotFound, ValidationError

SUPPRESSION_MONTHS = 3
NO_PROFILE_MESSAGE = "You have not created a donor profile yet."
FUTURE_DATE_MESSAGE = "The donation date cannot be in the future."
SAME_DATE_MESSAGE = "A donation on this date is already recorded."

REPORT_SCHEMA = {"donation_date": v.Field(v.iso_date())}


def suppression_end(donation_date: date) -> date:
    """End of the cooldown: donation date + 3 calendar months (Req 13.1, 13.3)."""
    return add_calendar_months(donation_date, SUPPRESSION_MONTHS)


def latest_suppression(items: Iterable[Mapping[str, Any]]) -> Optional[str]:
    """Latest ``suppression_until`` over non-voided donations, or ``None`` (Req 13.5)."""
    ends = [i["suppression_until"] for i in items if i.get("status") != "voided" and i.get("suppression_until")]
    return max(ends) if ends else None  # ISO dates sort as strings


def _check_date(donation_date: date, today: date, field: str = "donation_date") -> None:
    if donation_date > today:
        raise ValidationError(fields={field: FUTURE_DATE_MESSAGE})


def record(
    donor_id: str,
    donation_date: date,
    *,
    source: str,
    actor_id: str,
    actor_role: str,
    today: Optional[date] = None,
    now: Optional[str] = None,
    not_found_message: str = NO_PROFILE_MESSAGE,
) -> dict:
    """Record one donation and update the donor's suppression date atomically.

    Returns the stored donation item. Raises ``NotFound`` (no profile),
    ``ValidationError`` (future date) or ``Conflict`` (same date already
    recorded, or the profile kept changing).
    """
    if source not in donations.SOURCES:
        raise ValueError("Unknown donation source.")
    _check_date(donation_date, today or today_ist())
    date_text = format_iso_date(donation_date)
    end_text = format_iso_date(suppression_end(donation_date))

    for attempt in range(2):
        donor = donors.get_donor(donor_id)
        if donor is None:
            raise NotFound(not_found_message)
        history = donations.list_for_donor(donor_id)
        if any(d.get("donation_date") == date_text and d.get("status") != "voided" for d in history):
            raise Conflict(SAME_DATE_MESSAGE)

        timestamp = now or utc_timestamp()
        donation_id = new_uuid()
        item = {
            "donor_id": donor_id,
            "donation_sk": donations.donation_sk(date_text, donation_id),
            "donation_id": donation_id,
            "donation_date": date_text,
            "source": source,
            "recorded_by": actor_id,
            "suppression_until": end_text,
            "status": "recorded",
            "created_at": timestamp,
            "updated_at": timestamp,
            "updated_by": actor_id,
        }
        donor_end = latest_suppression([*history, item])
        audit_op = audit_service.record_op(
            actor_id=actor_id, actor_role=actor_role, action="DONATION_RECORDED", category="donation",
            target_type="DONOR", target_id=donor_id,
            details={"donation_id": donation_id, "donation_date": date_text, "suppression_until": end_text,
                     "source": source, "donor_suppression_until": donor_end},
        )
        try:
            donations.record_donation(
                item, donor_suppression_until=donor_end, expected_donor_version=int(donor["version"]),
                extra_ops=[audit_op], now=timestamp,
            )
            return item
        except Conflict:
            if attempt == 1:
                raise
    raise AssertionError("unreachable")


def report_own(account: Mapping[str, Any], body: Any, *, today: Optional[date] = None,
               now: Optional[str] = None) -> dict:
    """``POST /donors/me/donations``: the caller reports their own donation (Req 12.1).

    Body ``{"donation_date": "YYYY-MM-DD"}``. Returns
    ``{"donation_id", "donation_date", "suppression_until"}``.
    """
    data = v.validate(body, REPORT_SCHEMA)
    item = record(
        account["user_id"], data["donation_date"], source="donor", actor_id=account["user_id"],
        actor_role=account.get("role", "donor"), today=today, now=now,
    )
    return {"donation_id": item["donation_id"], "donation_date": item["donation_date"],
            "suppression_until": item["suppression_until"]}


# --- Administrator functions (task 9.2; Req 12.2, 12.6, 13.8) ----------------
# Routes are added in task 11.6. The role check here is a second layer behind
# ``rbac.require_role("admin", "super_admin")`` on those routes.

ADMIN_ROLES = ("admin", "super_admin")
DONOR_NOT_FOUND_MESSAGE = "Donor not found."
DONATION_NOT_FOUND_MESSAGE = "The donation record was not found."
VOIDED_MESSAGE = "This donation has been voided and cannot be changed."
SAME_AS_CURRENT_MESSAGE = "The new date is the same as the current date."

ADMIN_RECORD_SCHEMA = {"donation_date": v.Field(v.iso_date())}
ADMIN_UPDATE_SCHEMA = {
    "action": v.Field(v.enum(("correct", "void"))),
    "donation_date": v.Field(v.iso_date(), required=False),
    "reason": v.Field(v.string(3, 300)),
}


def _require_admin(account: Mapping[str, Any]) -> None:
    from utils.errors import Forbidden

    if account.get("role") not in ADMIN_ROLES:
        raise Forbidden()


def _public(item: Mapping[str, Any]) -> dict:
    return {k: item.get(k) for k in ("donation_id", "donation_date", "source", "suppression_until", "status")}


def admin_record(account: Mapping[str, Any], donor_id: str, body: Any, *, today: Optional[date] = None,
                 now: Optional[str] = None) -> dict:
    """Record a donation for a donor (source ``admin``, Req 12.2). Body ``{"donation_date"}``."""
    _require_admin(account)
    data = v.validate(body, ADMIN_RECORD_SCHEMA)
    item = record(donor_id, data["donation_date"], source="admin", actor_id=account["user_id"],
                  actor_role=account["role"], today=today, now=now, not_found_message=DONOR_NOT_FOUND_MESSAGE)
    return _public(item)


def admin_update(account: Mapping[str, Any], donor_id: str, donation_id: str, body: Any, *,
                 today: Optional[date] = None, now: Optional[str] = None) -> dict:
    """Correct the date of, or void, one donation (Req 12.6, 13.8).

    Body ``{"action": "correct", "donation_date": "YYYY-MM-DD", "reason": "..."}``
    or ``{"action": "void", "reason": "..."}``. The donor's
    ``suppression_until`` is recalculated over the remaining non-voided
    donations in the same transaction; voiding the only donation clears it.
    The audit event keeps the old and new values (``DONATION_CORRECTED`` /
    ``DONATION_VOIDED``). Returns the updated donation.
    """
    _require_admin(account)
    data = v.validate(body, ADMIN_UPDATE_SCHEMA)
    action = data["action"]
    if action == "correct":
        if "donation_date" not in data:
            raise ValidationError(fields={"donation_date": "Enter the corrected donation date."})
        _check_date(data["donation_date"], today or today_ist())
    elif "donation_date" in data:
        raise ValidationError(fields={"donation_date": "Do not send a date when voiding a donation."})

    for attempt in range(2):
        donor = donors.get_donor(donor_id)
        if donor is None:
            raise NotFound(DONOR_NOT_FOUND_MESSAGE)
        history = donations.list_for_donor(donor_id)
        old = next((d for d in history if d.get("donation_id") == donation_id), None)
        if old is None:
            raise NotFound(DONATION_NOT_FOUND_MESSAGE)
        if old.get("status") == "voided":
            raise Conflict(VOIDED_MESSAGE)

        timestamp = now or utc_timestamp()
        new = {**old, "updated_at": timestamp, "updated_by": account["user_id"]}
        if action == "correct":
            date_text = format_iso_date(data["donation_date"])
            if date_text == old["donation_date"]:
                raise ValidationError(fields={"donation_date": SAME_AS_CURRENT_MESSAGE})
            if any(d.get("donation_date") == date_text and d.get("status") != "voided" for d in history):
                raise Conflict(SAME_DATE_MESSAGE)
            new.update({
                "donation_date": date_text,
                "donation_sk": donations.donation_sk(date_text, donation_id),
                "suppression_until": format_iso_date(suppression_end(data["donation_date"])),
                "status": "corrected",
            })
            audit_action = "DONATION_CORRECTED"
        else:
            new["status"] = "voided"
            audit_action = "DONATION_VOIDED"

        remaining = [new if d.get("donation_id") == donation_id else d for d in history]
        donor_end = latest_suppression(remaining)
        audit_op = audit_service.record_op(
            actor_id=account["user_id"], actor_role=account["role"], action=audit_action, category="donation",
            target_type="DONOR", target_id=donor_id,
            details={
                "donation_id": donation_id,
                "reason": data["reason"],
                "old": {"donation_date": old["donation_date"], "suppression_until": old["suppression_until"],
                        "status": old["status"]},
                "new": {"donation_date": new["donation_date"], "suppression_until": new["suppression_until"],
                        "status": new["status"]},
                "donor_suppression_until": {"old": donor.get("suppression_until"), "new": donor_end},
            },
        )
        try:
            donations.replace_donation(
                old, new, donor_suppression_until=donor_end, expected_donor_version=int(donor["version"]),
                extra_ops=[audit_op], now=timestamp,
            )
            return _public(new)
        except Conflict:
            if attempt == 1:
                raise
    raise AssertionError("unreachable")
