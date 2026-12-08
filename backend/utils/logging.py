"""Privacy-conscious structured logging (design 4.3, 7.9; Req 11.2, 19.3, 21.8).

- One JSON object per line on stdout, which Lambda sends to CloudWatch Logs.
- Every record carries the current API Gateway request ID when one is bound.
- Sensitive keys are removed from structured fields wherever they appear:
  OTPs, tokens, authorization headers, secrets, peppers, addresses,
  coordinates, raw request bodies and headers.
- Mobile numbers are masked (``+91******1234``) in field values and in the
  message text.
- Exception details: only the exception type is logged, never its message.
- ``emit_metric`` writes CloudWatch Embedded Metric Format (EMF) lines, so
  custom metrics need no extra API calls.

Usage::

    from utils.logging import get_logger
    log = get_logger(__name__)
    log.info("otp_requested", extra={"fields": {"purpose": "seeker", "mobile": mobile}})

Note: this module is ``utils.logging``. ``import logging`` below refers to the
standard library, because ``backend/`` (not ``backend/utils/``) is on sys.path.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

_ROOT_LOGGER_NAME = "kbdc"

# Keys whose values must never be logged (compared after normalising: lower
# case, "-" and spaces as "_"). Any key ending in "token" is also removed.
_DENY_KEYS = frozenset(
    {
        "otp",
        "otp_hash",
        "pin",
        "pin_hash",
        "pin_salt",
        "new_pin",
        "current_pin",
        "authorization",
        "password",
        "password_hash",
        "salt",
        "hash",
        "secret",
        "secret_string",
        "pepper",
        "current_key",
        "previous_key",
        "address",
        "lat",
        "lng",
        "latitude",
        "longitude",
        "coords",
        "residence_coords",
        "ref_point",
        "body",
        "headers",
        "multi_value_headers",
        "multivalueheaders",
        "cookie",
        "cookies",
    }
)

# Keys whose values are phone numbers: always masked, even if unusually formatted.
_PHONE_KEYS = frozenset({"mobile", "phone", "mobile_number", "phone_number", "mobile_e164"})

# Indian mobile numbers with optional +91 / 91 / 0 prefix, optional separator
# after the prefix, and the common "98765 43210" / "98765-43210" grouping.
# The last four digits are kept: group(2)[-4:].
# Letters on either side mean the digits are part of an identifier (for
# example the tail of a UUID such as "...-b09323098196"), not a phone number.
_MOBILE_RE = re.compile(r"(?<![0-9A-Za-z])(?:\+?91[\s-]?|0)?([6-9]\d{4})[\s-]?(\d{5})(?![0-9A-Za-z])")

_MAX_DEPTH = 6

_request_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "kbdc_request_id", default=None
)
_configured = False


def _normalise_key(key: Any) -> str:
    return str(key).strip().lower().replace("-", "_").replace(" ", "_")


def _is_denied(key: Any) -> bool:
    k = _normalise_key(key)
    return k in _DENY_KEYS or k.endswith("token")


def mask_mobile(value: str) -> str:
    """Mask every Indian mobile number in ``value``, keeping the last four digits."""
    return _MOBILE_RE.sub(lambda m: "+91******" + m.group(2)[-4:], value)


def _mask_phone_value(value: Any) -> Any:
    if not isinstance(value, str):
        return "[MASKED]"
    masked = mask_mobile(value)
    if masked != value:
        return masked
    digits = re.sub(r"\D", "", value)
    return "******" + digits[-4:] if len(digits) >= 4 else "[MASKED]"


def sanitise(value: Any, _depth: int = 0) -> Any:
    """Return a copy of ``value`` that is safe to log.

    Dicts lose denied keys and have phone keys masked; strings have mobile
    numbers masked; nested lists/dicts are processed up to a fixed depth.
    """
    if _depth > _MAX_DEPTH:
        return "[TRUNCATED]"
    if isinstance(value, Mapping):
        clean = {}
        for key, item in value.items():
            if _is_denied(key):
                continue
            if _normalise_key(key) in _PHONE_KEYS:
                clean[str(key)] = _mask_phone_value(item)
            else:
                clean[str(key)] = sanitise(item, _depth + 1)
        return clean
    if isinstance(value, (list, tuple, set, frozenset)):
        return [sanitise(item, _depth + 1) for item in value]
    if isinstance(value, str):
        return mask_mobile(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    # Anything else (Decimal, datetime, objects) is logged as masked text.
    return mask_mobile(str(value))


def bind_request_id(request_id: Optional[str]) -> contextvars.Token:
    """Attach ``request_id`` to all log records in the current context."""
    return _request_id.set(request_id)


def reset_request_id(token: contextvars.Token) -> None:
    _request_id.reset(token)


def current_request_id() -> Optional[str]:
    return _request_id.get()


# Standard LogRecord attributes; anything else on a record came from ``extra``.
_RECORD_ATTRS = frozenset(
    vars(logging.LogRecord("x", logging.INFO, "x", 0, "x", None, None)).keys()
) | {"message", "asctime", "taskName"}


class JsonFormatter(logging.Formatter):
    """Format records as one sanitised JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": mask_mobile(record.getMessage()),
        }
        request_id = getattr(record, "request_id", None) or current_request_id()
        if request_id:
            entry["request_id"] = request_id

        extras = {k: v for k, v in vars(record).items() if k not in _RECORD_ATTRS and k != "request_id"}
        # Callers may pass structured data as extra={"fields": {...}}.
        fields = extras.pop("fields", None)
        if isinstance(fields, Mapping):
            extras.update(fields)
        if extras:
            entry.update(sanitise(extras))

        if record.exc_info and record.exc_info[0] is not None:
            # Type only: exception messages can contain request data.
            entry["error_type"] = record.exc_info[0].__name__
        return json.dumps(entry, ensure_ascii=False, default=str, separators=(",", ":"))


def _configure() -> None:
    global _configured
    if _configured:
        return
    root = logging.getLogger(_ROOT_LOGGER_NAME)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.handlers[:] = [handler]
    root.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
    # Keep application logs out of the Lambda runtime's root handler, which
    # would print them a second time in plain text.
    root.propagate = False
    _configured = True


def get_logger(name: str) -> logging.Logger:
    """Return a logger under the ``kbdc`` hierarchy with JSON output."""
    _configure()
    if name == _ROOT_LOGGER_NAME or name.startswith(_ROOT_LOGGER_NAME + "."):
        return logging.getLogger(name)
    return logging.getLogger(f"{_ROOT_LOGGER_NAME}.{name}")


# --- CloudWatch Embedded Metric Format --------------------------------------

METRIC_NAMESPACE = "KBDC"


def emit_metric(
    name: str,
    value: float = 1,
    unit: str = "Count",
    dimensions: Optional[Mapping[str, str]] = None,
    stream: Any = None,
) -> None:
    """Write one EMF metric line. Dimensions always include ``Environment``.

    When extra dimensions are given, the metric is also published with
    ``Environment`` alone, so one CloudWatch alarm per environment can watch
    the total (alarms must name the exact dimension set; task 17.1).
    Only pass non-sensitive dimension values (purpose, function name, outcome).
    """
    dims = {"Environment": os.environ.get("ENV_NAME", "unknown")}
    if dimensions:
        dims.update({str(k): mask_mobile(str(v)) for k, v in dimensions.items()})
    dimension_sets = [["Environment"]]
    if len(dims) > 1:
        dimension_sets.append(list(dims.keys()))
    payload = {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": METRIC_NAMESPACE,
                    "Dimensions": dimension_sets,
                    "Metrics": [{"Name": name, "Unit": unit}],
                }
            ],
        },
        name: value,
        **dims,
    }
    out = stream if stream is not None else sys.stdout
    out.write(json.dumps(payload, separators=(",", ":")) + "\n")
    out.flush()


__all__: Iterable[str] = (
    "bind_request_id",
    "current_request_id",
    "emit_metric",
    "get_logger",
    "JsonFormatter",
    "mask_mobile",
    "reset_request_id",
    "sanitise",
)
