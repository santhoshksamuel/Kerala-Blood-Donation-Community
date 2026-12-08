"""Platform settings for super administrators (design 7.8, 9.2; Req 18.4, 18.6; A-15).

``get_platform_settings(account)``
    ``{"settings": {...effective values...}, "bounds": {...}, "version",
    "updated_at", "updated_by"}``. Values are read fresh (not from the
    60-second cache) so the page shows what is stored now.

``update_platform_settings(account, body)``
    ``body`` is a partial map of setting keys, plus an optional ``version``
    (if given it must match the stored version, otherwise 409). Every key is
    checked against the hard bounds in ``utils.config.SETTINGS_SCHEMA``;
    unknown keys and out-of-bound values are rejected with field errors
    (Req 18.4). Only changed keys are written; the full effective settings
    are stored so later default changes in code never silently alter a
    deployed value. ``SETTINGS_UPDATED`` (category ``settings``) records old
    and new values for each changed key, in the same transaction. A request
    that changes nothing writes nothing.

Other Lambda containers apply new values within 60 seconds (settings cache).
Only super administrators may call these functions.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from repositories import reference_repository as ref
from services import audit_service
from utils import config
from utils.errors import Conflict, Forbidden, ValidationError


def _require_super(account: Mapping[str, Any]) -> None:
    if account.get("role") != "super_admin":
        raise Forbidden()


def bounds() -> Dict[str, dict]:
    """Allowed range or form of each setting (for the settings page)."""
    out = {}
    for key, spec in config.SETTINGS_SCHEMA.items():
        entry = {"type": spec["type"], "default": spec["default"]}
        if spec["type"] == "int":
            entry.update({"min": spec["min"], "max": spec["max"]})
        if spec["type"] == "hosts":
            entry["max_items"] = spec["max_items"]
        out[key] = entry
    return out


def _current() -> tuple:
    item = ref.get_settings_item()
    config.clear_settings_cache()
    return config.get_settings(), item


def get_platform_settings(account: Mapping[str, Any]) -> dict:
    _require_super(account)
    effective, item = _current()
    return {"settings": effective, "bounds": bounds(), "version": (item or {}).get("version"),
            "updated_at": (item or {}).get("updated_at"), "updated_by": (item or {}).get("updated_by")}


def update_platform_settings(account: Mapping[str, Any], body: Any, *, now: Optional[str] = None) -> dict:
    _require_super(account)
    if not isinstance(body, Mapping):
        raise ValidationError("Send the settings to change as a JSON object.")
    update = dict(body)
    expected = update.pop("version", None)
    if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int)):
        raise ValidationError(fields={"version": "Must be a whole number."})
    effective, item = _current()
    stored_version = (item or {}).get("version")
    if expected is not None and expected != stored_version:
        raise Conflict("Settings were changed elsewhere. Reload and try again.")

    merged = config.validate_settings_update(update, current=effective)  # unknown keys / bounds -> 400
    changes = {k: {"old": effective.get(k), "new": merged[k]} for k in update if merged[k] != effective.get(k)}
    if not changes:
        return get_platform_settings(account)

    audit_op = audit_service.record_op(
        actor_id=account["user_id"], actor_role=account["role"], action="SETTINGS_UPDATED", category="settings",
        target_type="SETTINGS", target_id="platform", details={"changes": changes},
    )
    ref.save_settings(merged, expected_version=stored_version, updated_by=account["user_id"],
                      extra_ops=(audit_op,), now=now)
    return get_platform_settings(account)
