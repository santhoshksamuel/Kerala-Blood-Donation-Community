"""Configuration: environment variables, cached secrets, platform settings.

Environment variables
    ``require_env`` / ``get_env`` read Lambda environment variables. A missing
    required variable raises ``ConfigError`` with the variable name, so a
    misconfigured function fails at start-up with a clear message.

Secrets (design 7.7)
    ``get_secret_json(env_var)`` reads the Secrets Manager secret whose ARN or
    name is in ``env_var`` and caches the parsed JSON in memory for
    ``SECRET_CACHE_SECONDS`` (5 minutes) per Lambda container. Secret values
    are never logged; errors log the exception type only.

Platform settings (design 7.8; Req 18.4)
    ``get_settings()`` returns the effective settings: stored values merged
    over defaults, cached for ``SETTINGS_CACHE_SECONDS`` (60 s). Stored values
    outside the hard bounds are ignored in favour of the default.
    ``validate_settings_update`` checks a partial update against the same
    bounds (used by the super-admin settings service).

    The stored settings are loaded through a loader registered with
    ``register_settings_loader`` (the reference repository, task 2.8), so this
    module does not depend on the data layer.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Callable, Dict, Mapping, Optional

from utils.errors import ServiceUnavailable, ValidationError
from utils.logging import get_logger

_log = get_logger("config")

SECRET_CACHE_SECONDS = 300
SETTINGS_CACHE_SECONDS = 60


class ConfigError(RuntimeError):
    """Raised when the function is deployed with missing or invalid configuration."""


# --- Environment variables --------------------------------------------------

def get_env(name: str, default: Optional[str] = None) -> Optional[str]:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if value in (None, ""):
        raise ConfigError(f"Required environment variable {name} is not set.")
    return value


def env_name() -> str:
    """Deployment environment: ``dev`` or ``prod``."""
    value = require_env("ENV_NAME")
    if value not in ("dev", "prod"):
        raise ConfigError("ENV_NAME must be 'dev' or 'prod'.")
    return value


def is_prod() -> bool:
    return env_name() == "prod"


def allowed_origin() -> Optional[str]:
    return get_env("ALLOWED_ORIGIN")


def table_name(logical_name: str) -> str:
    """DynamoDB table name from ``TABLE_<LOGICAL_NAME>`` (set in task 2.1)."""
    return require_env(f"TABLE_{logical_name.upper()}")


# --- Secrets Manager --------------------------------------------------------

_secret_cache: Dict[str, tuple] = {}
_secret_lock = threading.Lock()
_secrets_client: Any = None


def set_secrets_client(client: Any) -> None:
    """Inject a Secrets Manager client (tests) and clear the cache."""
    global _secrets_client
    _secrets_client = client
    clear_secret_cache()


def clear_secret_cache() -> None:
    with _secret_lock:
        _secret_cache.clear()


def _client() -> Any:
    global _secrets_client
    if _secrets_client is None:
        import boto3  # provided by the Lambda runtime

        _secrets_client = boto3.client("secretsmanager")
    return _secrets_client


def get_secret_json(env_var: str, *, now: Optional[float] = None) -> dict:
    """Return the JSON secret referenced by environment variable ``env_var``.

    ``env_var`` holds the secret ARN or name (for example ``SECRET_JWT_KEYS``).
    The parsed value is cached per container for ``SECRET_CACHE_SECONDS``.
    """
    secret_id = require_env(env_var)
    current = time.monotonic() if now is None else now
    with _secret_lock:
        cached = _secret_cache.get(secret_id)
        if cached and current - cached[0] < SECRET_CACHE_SECONDS:
            return cached[1]
    try:
        response = _client().get_secret_value(SecretId=secret_id)
        value = json.loads(response["SecretString"])
    except Exception as exc:  # noqa: BLE001 - never log the value or message
        _log.error("secret_read_failed", extra={"env_var": env_var, "error_type": type(exc).__name__})
        raise ServiceUnavailable() from None
    if not isinstance(value, dict):
        _log.error("secret_not_json_object", extra={"env_var": env_var})
        raise ServiceUnavailable()
    with _secret_lock:
        _secret_cache[secret_id] = (current, value)
    return value


# --- Platform settings ------------------------------------------------------

_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def _int(default: int, low: int, high: int) -> dict:
    return {"type": "int", "default": default, "min": low, "max": high}


def _bool(default: bool) -> dict:
    return {"type": "bool", "default": default}


# Defaults are placeholders until AD-010 and OD-06 are decided
# (design 7.8, OD-24). Hard bounds cannot be changed through the API.
# The OTP, seeker-session and contact-reveal settings were removed by
# Change 001 (design 14.6); stored values for them are ignored.
SETTINGS_SCHEMA: Dict[str, dict] = {
    "custom_radius_min_km": _int(5, 1, 150),
    "custom_radius_max_km": _int(150, 1, 150),
    "max_willingness_locations": _int(5, 1, 20),
    "radius_search_enabled": _bool(False),
    # Residence coordinates may be used for matching only if AD-002 allows it.
    "allow_residence_coordinates": _bool(False),
    # Source IP in audit events only if AD-013 allows it.
    "audit_store_source_ip": _bool(False),
    "directions_allowed_hosts": {
        "type": "hosts",
        "default": ["www.google.com", "maps.google.com", "maps.app.goo.gl", "www.openstreetmap.org"],
        "max_items": 20,
    },
}


def default_settings() -> dict:
    return {key: (list(spec["default"]) if isinstance(spec["default"], list) else spec["default"])
            for key, spec in SETTINGS_SCHEMA.items()}


def _check_value(key: str, value: Any) -> Optional[str]:
    """Return an error message, or ``None`` if ``value`` is valid for ``key``."""
    spec = SETTINGS_SCHEMA[key]
    kind = spec["type"]
    if kind == "int":
        # bool is a subclass of int; reject it explicitly.
        if isinstance(value, bool) or not isinstance(value, int):
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            else:
                return "Must be a whole number."
        if not spec["min"] <= value <= spec["max"]:
            return f"Must be between {spec['min']} and {spec['max']}."
        return None
    if kind == "bool":
        return None if isinstance(value, bool) else "Must be true or false."
    if kind == "hosts":
        if not isinstance(value, list) or not 1 <= len(value) <= spec["max_items"]:
            return f"Must be a list of 1 to {spec['max_items']} host names."
        for host in value:
            if not isinstance(host, str) or not _HOST_RE.match(host):
                return "Each entry must be a lower-case host name such as maps.google.com."
        return None
    return "Unsupported setting."


def _normalise(key: str, value: Any) -> Any:
    if SETTINGS_SCHEMA[key]["type"] == "int" and isinstance(value, float):
        return int(value)
    if SETTINGS_SCHEMA[key]["type"] == "hosts":
        return list(value)
    return value


def _cross_field_errors(settings: Mapping[str, Any]) -> Dict[str, str]:
    if settings["custom_radius_min_km"] > settings["custom_radius_max_km"]:
        return {"custom_radius_min_km": "Must not be greater than custom_radius_max_km."}
    return {}


def validate_settings_update(update: Mapping[str, Any], current: Optional[Mapping[str, Any]] = None) -> dict:
    """Validate a partial settings update and return the full merged settings.

    Raises ``ValidationError`` listing every invalid or unknown key.
    """
    if not isinstance(update, Mapping) or not update:
        raise ValidationError("Provide at least one setting to change.")
    errors: Dict[str, str] = {}
    for key, value in update.items():
        if key not in SETTINGS_SCHEMA:
            errors[str(key)] = "Unknown setting."
            continue
        message = _check_value(key, value)
        if message:
            errors[key] = message
    if errors:
        raise ValidationError(fields=errors)
    base_values = dict(current) if current is not None else get_settings()
    # Keys removed from the schema (Change 001 OTP/reveal settings) are dropped.
    merged = {key: value for key, value in base_values.items() if key in SETTINGS_SCHEMA}
    for key in SETTINGS_SCHEMA:
        merged.setdefault(key, default_settings()[key])
    merged.update({key: _normalise(key, value) for key, value in update.items()})
    errors = _cross_field_errors(merged)
    if errors:
        raise ValidationError(fields=errors)
    return merged


def _effective(stored: Mapping[str, Any]) -> dict:
    """Merge stored values over defaults, ignoring anything invalid."""
    settings = default_settings()
    for key, value in (stored or {}).items():
        if key not in SETTINGS_SCHEMA:
            continue
        if _check_value(key, value) is None:
            settings[key] = _normalise(key, value)
        else:
            _log.warning("stored_setting_ignored", extra={"setting": key})
    if _cross_field_errors(settings):
        _log.warning("stored_setting_ignored", extra={"setting": "custom_radius_min_km"})
        settings["custom_radius_min_km"] = SETTINGS_SCHEMA["custom_radius_min_km"]["default"]
        settings["custom_radius_max_km"] = SETTINGS_SCHEMA["custom_radius_max_km"]["default"]
    return settings


_settings_loader: Callable[[], Mapping[str, Any]] = lambda: {}
_settings_cache: Optional[tuple] = None
_settings_lock = threading.Lock()


def register_settings_loader(loader: Callable[[], Mapping[str, Any]]) -> None:
    """Register the function that reads stored settings (reference repository)."""
    global _settings_loader
    _settings_loader = loader
    clear_settings_cache()


def clear_settings_cache() -> None:
    global _settings_cache
    with _settings_lock:
        _settings_cache = None


def get_settings(*, now: Optional[float] = None) -> dict:
    """Effective platform settings, cached for ``SETTINGS_CACHE_SECONDS``.

    If the stored settings cannot be read, defaults are used so that limits
    (radius, willingness) are always enforced.
    """
    global _settings_cache
    current = time.monotonic() if now is None else now
    with _settings_lock:
        if _settings_cache and current - _settings_cache[0] < SETTINGS_CACHE_SECONDS:
            return dict(_settings_cache[1])
    try:
        stored = _settings_loader() or {}
    except Exception as exc:  # noqa: BLE001
        _log.error("settings_read_failed", extra={"error_type": type(exc).__name__})
        stored = {}
    settings = _effective(stored)
    with _settings_lock:
        _settings_cache = (current, settings)
    return dict(settings)
