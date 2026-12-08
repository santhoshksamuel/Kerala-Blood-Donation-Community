"""Donation records: table T4 ``donations`` (design 5.3, 6.3; AP-10).

Item: ``donor_id`` (PK), ``donation_sk`` = ``<donation_date>#<donation_id>``
(SK, so a query returns newest first with ``ScanIndexForward=False``),
``donation_id``, ``donation_date`` (IST, ``YYYY-MM-DD``), ``source``
(``donor`` | ``admin``), ``recorded_by``, ``suppression_until``, ``status``
(``recorded`` | ``corrected`` | ``voided``), ``created_at``, ``updated_at``,
``updated_by``.

Rule enforced here: a donation and the donor's ``suppression_until`` are
never written separately. Every write is one transaction that also performs
a versioned update of the donor profile, so two concurrent donation writes
cannot leave the wrong suppression date (one of them fails with
``Conflict`` and is retried by the service).

Calculating dates and the donor's new ``suppression_until`` is the donation
service's job (tasks 9.1, 9.2).
"""

from __future__ import annotations

from typing import List, Optional, Sequence

from repositories import base
from repositories import donors_repository
from utils.errors import Conflict, NotFound

TABLE = "donations"
SOURCES = ("donor", "admin")
STATUSES = ("recorded", "corrected", "voided")


def donation_sk(donation_date: str, donation_id: str) -> str:
    if len(donation_date) != 10 or not donation_id or "#" in donation_id:
        raise ValueError("donation_date must be YYYY-MM-DD and donation_id must not contain '#'.")
    return f"{donation_date}#{donation_id}"


def _check_item(item: dict) -> None:
    required = ("donor_id", "donation_id", "donation_date", "source", "recorded_by", "suppression_until", "status")
    missing = [k for k in required if not item.get(k)]
    if missing:
        raise ValueError(f"Donation item is missing {missing}.")
    if item["source"] not in SOURCES or item["status"] not in STATUSES:
        raise ValueError("Invalid donation source or status.")
    if item.get("donation_sk") != donation_sk(item["donation_date"], item["donation_id"]):
        raise ValueError("donation_sk does not match donation_date and donation_id.")


# --- Reads ------------------------------------------------------------------

def list_for_donor(donor_id: str, *, consistent: bool = True, max_items: int = 200) -> List[dict]:
    """Donation history, newest first (AP-10)."""
    return base.query_all(
        TABLE,
        "donor_id = :d",
        values={":d": donor_id},
        forward=False,
        consistent=consistent,
        max_items=max_items,
    )


def get_by_id(donor_id: str, donation_id: str) -> Optional[dict]:
    """Find one donation by its ID within the donor's history."""
    for item in list_for_donor(donor_id):
        if item.get("donation_id") == donation_id:
            return item
    return None


# --- Writes (always together with the donor's suppression date) -------------

def _donor_suppression_op(donor_id: str, suppression_until: Optional[str], expected_version: int, now: Optional[str]) -> dict:
    if suppression_until:
        return donors_repository.update_op(
            donor_id, {"suppression_until": suppression_until}, expected_version=expected_version, now=now
        )
    return donors_repository.update_op(
        donor_id, {}, expected_version=expected_version, remove_fields=["suppression_until"], now=now
    )


def _run(donor_id: str, ops: Sequence[dict]) -> None:
    try:
        base.transact_write(ops)
    except base.ConditionFailed as exc:
        # The first operation is the donation put; it fails only for a duplicate.
        if exc.reasons and exc.reasons[0] == "ConditionalCheckFailed":
            raise Conflict("This donation is already recorded.") from None
        donors_repository.raise_for_failed_version(donor_id)


def record_donation(
    item: dict,
    *,
    donor_suppression_until: Optional[str],
    expected_donor_version: int,
    extra_ops: Sequence[dict] = (),
    now: Optional[str] = None,
) -> None:
    """Add a donation and set the donor's latest suppression date atomically."""
    _check_item(item)
    ops = [
        base.put_op(TABLE, item, condition="attribute_not_exists(donation_sk)"),
        _donor_suppression_op(item["donor_id"], donor_suppression_until, expected_donor_version, now),
        *extra_ops,
    ]
    _run(item["donor_id"], ops)


def replace_donation(
    old_item: dict,
    new_item: dict,
    *,
    donor_suppression_until: Optional[str],
    expected_donor_version: int,
    extra_ops: Sequence[dict] = (),
    now: Optional[str] = None,
) -> None:
    """Correct or void a donation and update the donor's suppression date atomically.

    The sort key contains the date, so a date correction deletes the old item
    and writes the new one (same ``donation_id``) in the same transaction.
    """
    _check_item(new_item)
    donor_id = old_item["donor_id"]
    if new_item["donor_id"] != donor_id or new_item["donation_id"] != old_item["donation_id"]:
        raise ValueError("A correction must keep the same donor and donation ID.")
    old_key = {"donor_id": donor_id, "donation_sk": old_item["donation_sk"]}
    ops: List[dict] = []
    if new_item["donation_sk"] == old_item["donation_sk"]:
        ops.append(base.put_op(TABLE, new_item, condition="attribute_exists(donation_sk)"))
    else:
        ops.append(base.delete_op(TABLE, old_key, condition="attribute_exists(donation_sk)"))
        ops.append(base.put_op(TABLE, new_item, condition="attribute_not_exists(donation_sk)"))
    ops.append(_donor_suppression_op(donor_id, donor_suppression_until, expected_donor_version, now))
    ops.extend(extra_ops)
    try:
        base.transact_write(ops)
    except base.ConditionFailed as exc:
        # First operation failing means the donation no longer exists as read.
        if exc.reasons and exc.reasons[0] == "ConditionalCheckFailed":
            raise NotFound("The donation record was not found.") from None
        donors_repository.raise_for_failed_version(donor_id)
