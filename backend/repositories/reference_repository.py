"""Reference data and platform settings: table T7 ``reference``
(design 5.3, 7.8; AP-18, AP-19).

Item layout (``pk`` / ``sk``):

=============  ======================  ====================================
Type           pk                      sk
=============  ======================  ====================================
district       ``DISTRICT``            district ID
taluk          ``TALUK#<district>``    taluk ID
local_body     ``LB#<district>``       local body ID (``taluk_ids`` list)
town           ``TOWN#<local_body>``   town ID (optional ``ref_point``)
pin_mapping    ``PIN#<pin_code>``      district ID
blood_group    ``BLOOD_GROUP``         code, e.g. ``O_POS``
questionnaire  ``QUESTIONNAIRE``       ``v<version>``
settings       ``SETTINGS``            ``platform``
=============  ======================  ====================================

Reference items are never deleted, only deactivated (``active = false``),
because donors and centres keep referring to them (A-12). There is no delete
function in this module.

Reads are cached in memory per Lambda container for ``CACHE_SECONDS``
(5 minutes). Writes clear this container's cache; other containers pick up
changes within 5 minutes.

Importing this module registers the stored platform settings with
``utils.config.get_settings``.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Dict, List, Mapping, Optional

from repositories import base
from utils import config
from utils.dates import utc_timestamp
from utils.errors import Conflict, NotFound

TABLE = "reference"
CACHE_SECONDS = 300

# type -> (pk prefix, needs parent)
_TYPES = {
    "district": ("DISTRICT", False),
    "taluk": ("TALUK", True),
    "local_body": ("LB", True),
    "town": ("TOWN", True),
    "pin_mapping": ("PIN", True),
    "blood_group": ("BLOOD_GROUP", False),
    "questionnaire": ("QUESTIONNAIRE", False),
}
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PROTECTED = frozenset({"pk", "sk", "version", "created_at", "ref_type"})

_cache: Dict[str, tuple] = {}
_cache_lock = threading.Lock()


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _check_id(value: Optional[str], name: str) -> str:
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise ValueError(f"{name} must be 1-64 letters, digits, '_' or '-'.")
    return value


def _pk(ref_type: str, parent: Optional[str]) -> str:
    if ref_type not in _TYPES:
        raise ValueError("Unknown reference type.")
    prefix, needs_parent = _TYPES[ref_type]
    if needs_parent:
        return f"{prefix}#{_check_id(parent, 'parent')}"
    if parent:
        raise ValueError(f"{ref_type} items have no parent.")
    return prefix


# --- Generic reads ----------------------------------------------------------

def _list_partition(pk: str, *, now: Optional[float] = None) -> List[dict]:
    current = time.monotonic() if now is None else now
    with _cache_lock:
        cached = _cache.get(pk)
        if cached and current - cached[0] < CACHE_SECONDS:
            return [dict(i) for i in cached[1]]
    items = base.query_all(TABLE, "pk = :pk", values={":pk": pk}, max_items=5000)
    with _cache_lock:
        _cache[pk] = (current, items)
    return [dict(i) for i in items]


def list_items(ref_type: str, parent: Optional[str] = None, *, include_inactive: bool = False) -> List[dict]:
    """All items of a type (under ``parent`` where required), sorted by ``sort`` then name."""
    items = _list_partition(_pk(ref_type, parent))
    if not include_inactive:
        items = [i for i in items if i.get("active", True)]
    return sorted(items, key=lambda i: (i.get("sort", 1_000_000), str(i.get("name_en", i.get("label", ""))), i["sk"]))


def get_item(ref_type: str, item_id: str, parent: Optional[str] = None) -> Optional[dict]:
    """One reference item (active or not); callers check ``active``."""
    _check_id(item_id, "id")
    for item in _list_partition(_pk(ref_type, parent)):
        if item["sk"] == item_id:
            return item
    return None


# --- Convenience reads (AP-18) ---------------------------------------------

def list_districts(**kw: Any) -> List[dict]:
    return list_items("district", **kw)


def list_taluks(district_id: str, **kw: Any) -> List[dict]:
    return list_items("taluk", district_id, **kw)


def list_local_bodies(district_id: str, *, taluk_id: Optional[str] = None, **kw: Any) -> List[dict]:
    items = list_items("local_body", district_id, **kw)
    if taluk_id:
        items = [i for i in items if taluk_id in (i.get("taluk_ids") or [])]
    return items


def list_towns(local_body_id: str, **kw: Any) -> List[dict]:
    return list_items("town", local_body_id, **kw)


def list_blood_groups(**kw: Any) -> List[dict]:
    return list_items("blood_group", **kw)


def districts_for_pin(pin_code: str) -> List[str]:
    """District IDs mapped to a PIN code (empty if no mapping exists, AD-003)."""
    return [i["sk"] for i in list_items("pin_mapping", pin_code)]


def get_questionnaire(version: int) -> Optional[dict]:
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("version must be a positive integer.")
    return get_item("questionnaire", f"v{version}")


def get_active_questionnaire() -> Optional[dict]:
    """Highest-numbered active questionnaire version."""
    active = [i for i in list_items("questionnaire") if i.get("active")]
    return max(active, key=lambda i: int(i["sk"][1:]), default=None)


# --- Writes (no deletes) ----------------------------------------------------

def create_item(
    ref_type: str,
    item_id: str,
    fields: Mapping[str, Any],
    *,
    parent: Optional[str] = None,
    extra_ops: tuple = (),
    now: Optional[str] = None,
) -> dict:
    """Create a reference item. Raises ``Conflict`` if it already exists."""
    _check_id(item_id, "id")
    bad = set(fields) & _PROTECTED
    if bad:
        raise ValueError(f"Protected attributes cannot be set: {sorted(bad)}")
    timestamp = now or utc_timestamp()
    item = {"active": True, **fields, "pk": _pk(ref_type, parent), "sk": item_id, "ref_type": ref_type,
            "version": 1, "created_at": timestamp, "updated_at": timestamp}
    try:
        base.transact_write([base.put_op(TABLE, item, condition="attribute_not_exists(pk)"), *extra_ops])
    except base.ConditionFailed as exc:
        if exc.reasons and exc.reasons[0] == "ConditionalCheckFailed":
            raise Conflict("This reference item already exists.") from None
        raise
    clear_cache()
    return item


def update_item(
    ref_type: str,
    item_id: str,
    set_fields: Mapping[str, Any],
    *,
    expected_version: int,
    parent: Optional[str] = None,
    extra_ops: tuple = (),
    now: Optional[str] = None,
) -> None:
    """Versioned update. Deactivate with ``{"active": False}``; there is no delete."""
    _check_id(item_id, "id")
    if not set_fields:
        raise ValueError("Nothing to update.")
    bad = set(set_fields) & _PROTECTED
    if bad:
        raise ValueError(f"Protected attributes cannot be changed: {sorted(bad)}")
    fields = {**set_fields, "updated_at": now or utc_timestamp()}
    names = {"#version": "version"}
    values: Dict[str, Any] = {":expected": expected_version, ":one": 1}
    parts = []
    for i, (name, value) in enumerate(fields.items()):
        names[f"#f{i}"] = name
        values[f":v{i}"] = value
        parts.append(f"#f{i} = :v{i}")
    key = {"pk": _pk(ref_type, parent), "sk": item_id}
    op = base.update_op(TABLE, key, "SET " + ", ".join(parts) + ", #version = #version + :one",
                        condition="attribute_exists(pk) AND #version = :expected", names=names, values=values)
    try:
        base.transact_write([op, *extra_ops])
    except base.ConditionFailed:
        clear_cache()
        if base.get_item(TABLE, key, consistent=True) is None:
            raise NotFound("The reference item was not found.") from None
        raise Conflict("This item was changed elsewhere. Reload and try again.") from None
    clear_cache()


# --- Platform settings (AP-19) ----------------------------------------------

_SETTINGS_KEY = {"pk": "SETTINGS", "sk": "platform"}


def get_settings_item() -> Optional[dict]:
    return base.get_item(TABLE, _SETTINGS_KEY, consistent=True)


def load_settings() -> dict:
    """Stored settings values (the loader registered with ``utils.config``)."""
    item = get_settings_item()
    return dict(item.get("values") or {}) if item else {}


def save_settings(values: Mapping[str, Any], *, expected_version: Optional[int], updated_by: str,
                  extra_ops: tuple = (), now: Optional[str] = None) -> int:
    """Replace the stored settings values. ``expected_version=None`` for the first save.

    Values must already be validated with ``utils.config.validate_settings_update``.
    Returns the new version.
    """
    timestamp = now or utc_timestamp()
    if expected_version is None:
        item = {**_SETTINGS_KEY, "values": dict(values), "version": 1, "updated_at": timestamp, "updated_by": updated_by}
        op = base.put_op(TABLE, item, condition="attribute_not_exists(pk)")
        new_version = 1
    else:
        op = base.update_op(
            TABLE, _SETTINGS_KEY,
            "SET #values = :vals, updated_at = :now, updated_by = :by, #version = #version + :one",
            condition="#version = :expected",
            names={"#values": "values", "#version": "version"},
            values={":vals": dict(values), ":now": timestamp, ":by": updated_by, ":one": 1, ":expected": expected_version},
        )
        new_version = expected_version + 1
    try:
        base.transact_write([op, *extra_ops])
    except base.ConditionFailed:
        raise Conflict("Settings were changed elsewhere. Reload and try again.") from None
    config.clear_settings_cache()
    return new_version


config.register_settings_loader(load_settings)
