"""HTTP helpers for API Gateway (REST, Lambda proxy integration).

Provides:
- ``json_response`` / ``no_content``: success responses with standard headers.
- ``error_response``: the standard error envelope (design 4.4).
- ``parse_json_body``: strict JSON object body parsing.
- ``get_request_id``: API Gateway request ID for correlation.
- ``api_handler``: decorator that turns ``AppError`` into its response and any
  other exception into ``INTERNAL_ERROR`` without leaking details.

CORS: the allowed origin comes from the ``ALLOWED_ORIGIN`` environment
variable (template parameter ``AllowedOrigin``). It is a single fixed origin,
never echoed from the request.
"""

from __future__ import annotations

import base64
import binascii
import functools
import json
import os
import traceback
from decimal import Decimal
from typing import Any, Callable, Mapping, Optional

from utils.errors import AppError, InternalError, ValidationError
from utils.logging import bind_request_id, get_logger, reset_request_id

# Request bodies in this API are small forms. Anything larger is rejected.
MAX_BODY_BYTES = 64 * 1024

_logger = get_logger("http")


def _json_default(value: Any) -> Any:
    """Serialise DynamoDB ``Decimal`` values and sets."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serialisable")


def _base_headers() -> dict:
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    origin = os.environ.get("ALLOWED_ORIGIN")
    if origin:
        headers["Access-Control-Allow-Origin"] = origin
        headers["Vary"] = "Origin"
    return headers


def json_response(
    status: int, body: Any, headers: Optional[Mapping[str, str]] = None
) -> dict:
    """Build a Lambda proxy response with a JSON body."""
    all_headers = _base_headers()
    if headers:
        all_headers.update(headers)
    return {
        "statusCode": status,
        "headers": all_headers,
        "body": json.dumps(body, default=_json_default, ensure_ascii=False, separators=(",", ":")),
    }


def no_content() -> dict:
    """204 response with no body."""
    headers = _base_headers()
    headers.pop("Content-Type", None)
    return {"statusCode": 204, "headers": headers, "body": ""}


def error_response(error: AppError, request_id: Optional[str]) -> dict:
    """Build the standard error envelope for an ``AppError``."""
    headers = {}
    if error.retry_after_seconds is not None:
        headers["Retry-After"] = str(error.retry_after_seconds)
    return json_response(
        error.status,
        {"error": error.to_body(), "request_id": request_id},
        headers,
    )


def get_request_id(event: Mapping[str, Any]) -> Optional[str]:
    """Return the API Gateway request ID, if present."""
    context = event.get("requestContext") or {}
    request_id = context.get("requestId")
    return request_id if isinstance(request_id, str) else None


def parse_json_body(event: Mapping[str, Any], *, required: bool = True) -> dict:
    """Parse the request body as a JSON object.

    Raises ``ValidationError`` if the body is missing (when required), too
    large, not valid JSON, or not a JSON object. Field-level validation is done
    separately (``utils.validation``).
    """
    raw = event.get("body")
    if raw is None or raw == "":
        if required:
            raise ValidationError("A JSON request body is required.")
        return {}

    if event.get("isBase64Encoded"):
        try:
            raw_bytes = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            raise ValidationError("The request body is not valid.") from None
    else:
        raw_bytes = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)

    if len(raw_bytes) > MAX_BODY_BYTES:
        raise ValidationError("The request body is too large.")

    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValidationError("The request body must be valid JSON.") from None

    if not isinstance(data, dict):
        raise ValidationError("The request body must be a JSON object.")
    return data


def _safe_trace(exc: BaseException) -> list:
    """Stack frames (file, line, function) without the exception message.

    Exception messages can contain request data (for example a ``KeyError``
    holding a phone number), so only the location is logged.
    """
    frames = traceback.extract_tb(exc.__traceback__)
    return [f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}" for f in frames]


def api_handler(func: Callable[[dict, Any], dict]) -> Callable[[dict, Any], dict]:
    """Decorator for Lambda handlers behind API Gateway.

    - ``AppError`` → its status and envelope.
    - Any other exception → 500 ``INTERNAL_ERROR``; the exception type and
      stack locations are logged with the request ID, never the message,
      the request body or the event.
    """

    @functools.wraps(func)
    def wrapper(event: dict, context: Any) -> dict:
        request_id = get_request_id(event or {})
        token = bind_request_id(request_id)
        try:
            return func(event, context)
        except AppError as error:
            return error_response(error, request_id)
        except Exception as exc:  # noqa: BLE001 - last-resort handler by design
            _logger.error(
                "unhandled_exception",
                extra={"error_type": type(exc).__name__, "trace": _safe_trace(exc)},
            )
            return error_response(InternalError(), request_id)
        finally:
            reset_request_id(token)

    return wrapper
