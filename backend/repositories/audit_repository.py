"""Append-only audit events: table T8 ``audit`` (design 5.3; AP-20; Req 19).

Item: ``target`` (PK, ``<TYPE>#<id>``), ``event_sk`` (SK,
``<timestamp>#<audit_id>``), ``audit_id``, ``actor_id``, ``actor_role``,
``action``, ``category``, ``outcome``, ``details`` (already sanitised by the
audit service), ``request_id``, ``day`` (IST date), optional ``source_ip``.

Append-only by construction:

- writes use ``attribute_not_exists(target)``, so an existing event can
  never be overwritten;
- this module has no update or delete functions;
- IAM grants application roles ``PutItem`` (and ``Query`` for the admin
  views) only (design 8.5).

Building and sanitising events is the audit service's job (task 13.1).
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from repositories import base

TABLE = "audit"
CATEGORIES = ("donor", "donation", "centre", "reference", "contact", "admin_mgmt", "settings", "security")
OUTCOMES = ("success", "denied", "failed")
_REQUIRED = ("target", "event_sk", "audit_id", "actor_id", "actor_role", "action", "category", "outcome", "day")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TARGET_RE = re.compile(r"^[A-Z_]+#[^\s]{1,200}$")


def _check_event(event: Mapping[str, Any]) -> None:
    missing = [k for k in _REQUIRED if not event.get(k)]
    if missing:
        raise ValueError(f"Audit event is missing {missing}.")
    if event["category"] not in CATEGORIES or event["outcome"] not in OUTCOMES:
        raise ValueError("Invalid audit category or outcome.")
    if not _TARGET_RE.match(event["target"]) or not _DAY_RE.match(event["day"]):
        raise ValueError("Invalid audit target or day.")
    if not event["event_sk"].endswith("#" + event["audit_id"]):
        raise ValueError("event_sk must end with the audit_id.")


def append_op(event: Mapping[str, Any]) -> dict:
    """Transaction operation that appends ``event`` (never overwrites)."""
    _check_event(event)
    return base.put_op(TABLE, event, condition="attribute_not_exists(#target)", names={"#target": "target"})


def append(event: Mapping[str, Any]) -> None:
    """Append one event. Raises on any failure so callers can fail closed (A-16)."""
    _check_event(event)
    base.put_item(TABLE, event, condition="attribute_not_exists(#target)", names={"#target": "target"})


def _category_filter(categories: Optional[Iterable[str]]) -> Tuple[Optional[str], Dict[str, Any], Dict[str, str]]:
    if categories is None:
        return None, {}, {}
    allowed = list(dict.fromkeys(categories))
    if not allowed or any(c not in CATEGORIES for c in allowed):
        raise ValueError("categories must be a non-empty list of known categories.")
    values = {f":c{i}": c for i, c in enumerate(allowed)}
    expression = " OR ".join(f"#cat = :c{i}" for i in range(len(allowed)))
    return f"({expression})", values, {"#cat": "category"}


def _query(
    key_condition: str,
    key_values: Dict[str, Any],
    *,
    index: Optional[str],
    categories: Optional[Iterable[str]],
    limit: int,
    start_key: Optional[dict],
    extra_names: Optional[Dict[str, str]] = None,
) -> Tuple[List[dict], Optional[dict]]:
    filter_expression, filter_values, names = _category_filter(categories)
    names = {**names, **(extra_names or {})}
    return base.query(
        TABLE,
        key_condition,
        values={**key_values, **filter_values},
        names=names or None,
        index=index,
        filter_expression=filter_expression,
        limit=limit,
        start_key=start_key,
        forward=False,  # newest first
    )


def query_by_target(target: str, *, categories: Optional[Iterable[str]] = None, limit: int = 50,
                    start_key: Optional[dict] = None) -> Tuple[List[dict], Optional[dict]]:
    """Events about one record, newest first."""
    if not _TARGET_RE.match(target or ""):
        raise ValueError("Invalid audit target.")
    return _query("#target = :t", {":t": target}, index=None, categories=categories, limit=limit,
                  start_key=start_key, extra_names={"#target": "target"})


def query_by_day(day: str, *, categories: Optional[Iterable[str]] = None, limit: int = 50,
                 start_key: Optional[dict] = None) -> Tuple[List[dict], Optional[dict]]:
    """Events on one IST day, newest first (GSI ``by-day``)."""
    if not _DAY_RE.match(day or ""):
        raise ValueError("day must be YYYY-MM-DD.")
    # "day" is a DynamoDB reserved word, so it is aliased as #day.
    filter_expression, filter_values, names = _category_filter(categories)
    return base.query(
        TABLE,
        "#day = :d",
        values={":d": day, **filter_values},
        names={"#day": "day", **names},
        index="by-day",
        filter_expression=filter_expression,
        limit=limit,
        start_key=start_key,
        forward=False,
    )


def query_by_actor(actor_id: str, *, categories: Optional[Iterable[str]] = None, limit: int = 50,
                   start_key: Optional[dict] = None) -> Tuple[List[dict], Optional[dict]]:
    """Events by one actor (admin user or seeker session), newest first (GSI ``by-actor``)."""
    if not actor_id:
        raise ValueError("actor_id is required.")
    return _query("actor_id = :a", {":a": actor_id}, index="by-actor", categories=categories, limit=limit,
                  start_key=start_key)
