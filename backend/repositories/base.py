"""DynamoDB access shared by all repositories (design 5; task 2.2).

Uses the low-level DynamoDB client with a small built-in type converter, so
the same code path runs in Lambda and in local checks (no dependency on
``boto3.dynamodb.types``).

Provides:

- ``serialize`` / ``deserialize``: Python values <-> DynamoDB attribute values.
  Floats are stored as exact decimal strings; numbers come back as ``int``
  when integral, otherwise ``float``. String sets come back as ``set``.
- ``get_item``, ``put_item``, ``update_item``, ``delete_item``, ``query``,
  ``batch_get``: thin wrappers taking plain Python values and logical table
  names (``users``, ``donors``, ...; see ``utils.config.table_name``).
- ``put_op`` / ``update_op`` / ``delete_op`` / ``check_op`` and
  ``transact_write``: atomic multi-item writes.
- Error mapping: a failed condition raises ``ConditionFailed`` (a
  ``Conflict``) so repositories can translate it; throttling raises
  ``ServiceUnavailable``; anything else raises ``InternalError``. Only the
  DynamoDB error code is logged.
- ``encode_page_token`` / ``decode_page_token``: opaque, HMAC-signed
  pagination tokens bound to a query context. Callers provide the key. Search
  results do NOT use these: their position is kept server-side on the seeker
  session, so donor IDs inside DynamoDB keys never reach the browser.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import time
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from utils import config
from utils.crypto import constant_time_equals
from utils.errors import Conflict, InternalError, ServiceUnavailable, ValidationError
from utils.logging import get_logger

_log = get_logger("repositories.base")

BATCH_GET_LIMIT = 100
TRANSACT_LIMIT = 100
_BATCH_RETRIES = 5

_THROTTLE_CODES = frozenset(
    {
        "ProvisionedThroughputExceededException",
        "ThrottlingException",
        "RequestLimitExceeded",
        "InternalServerError",
        "ServiceUnavailable",
    }
)


class ConditionFailed(Conflict):
    """A condition expression did not hold. ``reasons`` lists per-item codes for transactions."""

    def __init__(self, reasons: Optional[List[str]] = None) -> None:
        super().__init__()
        self.reasons = reasons or []


# --- Client -----------------------------------------------------------------

_client: Any = None


def set_client(client: Any) -> None:
    """Inject a DynamoDB client (local checks and tests)."""
    global _client
    _client = client


def client() -> Any:
    global _client
    if _client is None:
        import boto3  # provided by the Lambda runtime

        _client = boto3.client("dynamodb")
    return _client


def table_name(logical: str) -> str:
    return config.table_name(logical)


# --- Type conversion --------------------------------------------------------

def _number_string(value: Any) -> str:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Numbers must be finite.")
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Numbers must be finite.")
        return repr(value)
    return str(int(value))


def serialize(value: Any) -> dict:
    """Convert a Python value to a DynamoDB attribute value."""
    if value is None:
        return {"NULL": True}
    if isinstance(value, bool):
        return {"BOOL": value}
    if isinstance(value, (int, float, Decimal)):
        return {"N": _number_string(value)}
    if isinstance(value, str):
        return {"S": value}
    if isinstance(value, (bytes, bytearray)):
        return {"B": bytes(value)}
    if isinstance(value, Mapping):
        return {"M": {str(k): serialize(v) for k, v in value.items()}}
    if isinstance(value, (list, tuple)):
        return {"L": [serialize(v) for v in value]}
    if isinstance(value, (set, frozenset)):
        if not value:
            raise ValueError("DynamoDB cannot store empty sets; remove the attribute instead.")
        if all(isinstance(v, str) for v in value):
            return {"SS": sorted(value)}
        if all(isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) for v in value):
            return {"NS": sorted(_number_string(v) for v in value)}
        raise ValueError("Sets must contain only strings or only numbers.")
    raise TypeError(f"Cannot store values of type {type(value).__name__}.")


def _number(text: str) -> Any:
    dec = Decimal(text)
    return int(dec) if dec == dec.to_integral_value() else float(dec)


def deserialize(attribute: Mapping[str, Any]) -> Any:
    """Convert a DynamoDB attribute value to a Python value."""
    (kind, value), = attribute.items()
    if kind == "NULL":
        return None
    if kind == "BOOL":
        return bool(value)
    if kind == "N":
        return _number(value)
    if kind == "S":
        return value
    if kind == "B":
        return bytes(value)
    if kind == "M":
        return {k: deserialize(v) for k, v in value.items()}
    if kind == "L":
        return [deserialize(v) for v in value]
    if kind == "SS":
        return set(value)
    if kind == "NS":
        return {_number(v) for v in value}
    if kind == "BS":
        return {bytes(v) for v in value}
    raise ValueError(f"Unknown DynamoDB type {kind}.")


def serialize_item(item: Mapping[str, Any]) -> dict:
    return {str(k): serialize(v) for k, v in item.items()}


def deserialize_item(item: Optional[Mapping[str, Any]]) -> Optional[dict]:
    if item is None:
        return None
    return {k: deserialize(v) for k, v in item.items()}


def _values(values: Optional[Mapping[str, Any]]) -> Optional[dict]:
    return {k: serialize(v) for k, v in values.items()} if values else None


def _expression_args(
    condition: Optional[str] = None,
    names: Optional[Mapping[str, str]] = None,
    values: Optional[Mapping[str, Any]] = None,
) -> dict:
    args: Dict[str, Any] = {}
    if condition:
        args["ConditionExpression"] = condition
    if names:
        args["ExpressionAttributeNames"] = dict(names)
    if values:
        args["ExpressionAttributeValues"] = _values(values)
    return args


# --- Error mapping ----------------------------------------------------------

def _error_code(exc: BaseException) -> Optional[str]:
    response = getattr(exc, "response", None)
    if isinstance(response, Mapping):
        return (response.get("Error") or {}).get("Code")
    return None


def _call(operation: str, **kwargs: Any) -> Any:
    try:
        return getattr(client(), operation)(**kwargs)
    except Exception as exc:  # noqa: BLE001 - mapped below
        code = _error_code(exc)
        if code is None:
            _log.error("dynamodb_call_failed", extra={"operation": operation, "error_type": type(exc).__name__})
            raise InternalError() from None
        if code == "ConditionalCheckFailedException":
            raise ConditionFailed() from None
        if code == "TransactionCanceledException":
            reasons = [
                (r or {}).get("Code") or "None"
                for r in (getattr(exc, "response", {}) or {}).get("CancellationReasons", [])
            ]
            if "ConditionalCheckFailed" in reasons:
                raise ConditionFailed(reasons) from None
            if "TransactionConflict" in reasons:
                raise Conflict() from None
            _log.warning("dynamodb_transaction_cancelled", extra={"operation": operation, "reasons": reasons})
            raise ServiceUnavailable() from None
        if code in ("TransactionConflictException",):
            raise Conflict() from None
        if code in _THROTTLE_CODES:
            _log.warning("dynamodb_throttled", extra={"operation": operation, "code": code})
            raise ServiceUnavailable() from None
        _log.error("dynamodb_error", extra={"operation": operation, "code": code})
        raise InternalError() from None


# --- Single-item operations -------------------------------------------------

def get_item(
    logical: str,
    key: Mapping[str, Any],
    *,
    consistent: bool = False,
    projection: Optional[str] = None,
    names: Optional[Mapping[str, str]] = None,
) -> Optional[dict]:
    args: Dict[str, Any] = {"TableName": table_name(logical), "Key": serialize_item(key), "ConsistentRead": consistent}
    if projection:
        args["ProjectionExpression"] = projection
    if names:
        args["ExpressionAttributeNames"] = dict(names)
    return deserialize_item(_call("get_item", **args).get("Item"))


def put_item(
    logical: str,
    item: Mapping[str, Any],
    *,
    condition: Optional[str] = None,
    names: Optional[Mapping[str, str]] = None,
    values: Optional[Mapping[str, Any]] = None,
) -> None:
    _call("put_item", TableName=table_name(logical), Item=serialize_item(item),
          **_expression_args(condition, names, values))


def update_item(
    logical: str,
    key: Mapping[str, Any],
    update: str,
    *,
    condition: Optional[str] = None,
    names: Optional[Mapping[str, str]] = None,
    values: Optional[Mapping[str, Any]] = None,
    return_values: str = "ALL_NEW",
) -> Optional[dict]:
    response = _call(
        "update_item",
        TableName=table_name(logical),
        Key=serialize_item(key),
        UpdateExpression=update,
        ReturnValues=return_values,
        **_expression_args(condition, names, values),
    )
    return deserialize_item(response.get("Attributes"))


def delete_item(
    logical: str,
    key: Mapping[str, Any],
    *,
    condition: Optional[str] = None,
    names: Optional[Mapping[str, str]] = None,
    values: Optional[Mapping[str, Any]] = None,
) -> None:
    _call("delete_item", TableName=table_name(logical), Key=serialize_item(key),
          **_expression_args(condition, names, values))


# --- Query and batch reads --------------------------------------------------

def query(
    logical: str,
    key_condition: str,
    *,
    values: Mapping[str, Any],
    names: Optional[Mapping[str, str]] = None,
    index: Optional[str] = None,
    filter_expression: Optional[str] = None,
    projection: Optional[str] = None,
    limit: Optional[int] = None,
    start_key: Optional[Mapping[str, Any]] = None,
    forward: bool = True,
    consistent: bool = False,
) -> Tuple[List[dict], Optional[dict]]:
    """One page of a query. Returns ``(items, last_evaluated_key)``."""
    args: Dict[str, Any] = {
        "TableName": table_name(logical),
        "KeyConditionExpression": key_condition,
        "ExpressionAttributeValues": _values(values),
        "ScanIndexForward": forward,
    }
    if names:
        args["ExpressionAttributeNames"] = dict(names)
    if index:
        args["IndexName"] = index
    else:
        args["ConsistentRead"] = consistent  # GSIs do not support consistent reads
    if filter_expression:
        args["FilterExpression"] = filter_expression
    if projection:
        args["ProjectionExpression"] = projection
    if limit:
        args["Limit"] = int(limit)
    if start_key:
        args["ExclusiveStartKey"] = serialize_item(start_key)
    response = _call("query", **args)
    items = [deserialize_item(i) for i in response.get("Items", [])]
    return items, deserialize_item(response.get("LastEvaluatedKey"))


def query_all(logical: str, key_condition: str, *, max_items: int = 1000, **kwargs: Any) -> List[dict]:
    """All items of a query, following pages, up to ``max_items``."""
    items: List[dict] = []
    start = None
    while True:
        page, start = query(logical, key_condition, start_key=start, **kwargs)
        items.extend(page)
        if not start or len(items) >= max_items:
            return items[:max_items]


def batch_get(
    logical: str,
    keys: Sequence[Mapping[str, Any]],
    *,
    consistent: bool = True,
    projection: Optional[str] = None,
    names: Optional[Mapping[str, str]] = None,
    sleep: Any = time.sleep,
) -> List[dict]:
    """Read many items (chunks of 100), retrying unprocessed keys with backoff.

    Order of results is not guaranteed. Missing items are simply absent.
    """
    name = table_name(logical)
    results: List[dict] = []
    unique: List[dict] = []
    seen = set()
    for key in keys:
        marker = json.dumps(key, sort_keys=True, default=str)
        if marker not in seen:
            seen.add(marker)
            unique.append(serialize_item(key))
    for start in range(0, len(unique), BATCH_GET_LIMIT):
        request: Dict[str, Any] = {"Keys": unique[start:start + BATCH_GET_LIMIT], "ConsistentRead": consistent}
        if projection:
            request["ProjectionExpression"] = projection
        if names:
            request["ExpressionAttributeNames"] = dict(names)
        pending: Optional[dict] = {name: request}
        attempt = 0
        while pending:
            response = _call("batch_get_item", RequestItems=pending)
            results.extend(deserialize_item(i) for i in response.get("Responses", {}).get(name, []))
            pending = response.get("UnprocessedKeys") or None
            if pending:
                attempt += 1
                if attempt > _BATCH_RETRIES:
                    _log.warning("dynamodb_batch_get_incomplete", extra={"table": logical})
                    raise ServiceUnavailable()
                sleep(min(0.05 * (2 ** attempt), 1.0))
    return results


# --- Transactions -----------------------------------------------------------

def put_op(logical: str, item: Mapping[str, Any], *, condition: Optional[str] = None,
           names: Optional[Mapping[str, str]] = None, values: Optional[Mapping[str, Any]] = None) -> dict:
    return {"Put": {"TableName": table_name(logical), "Item": serialize_item(item),
                    **_expression_args(condition, names, values)}}


def update_op(logical: str, key: Mapping[str, Any], update: str, *, condition: Optional[str] = None,
              names: Optional[Mapping[str, str]] = None, values: Optional[Mapping[str, Any]] = None) -> dict:
    return {"Update": {"TableName": table_name(logical), "Key": serialize_item(key), "UpdateExpression": update,
                       **_expression_args(condition, names, values)}}


def delete_op(logical: str, key: Mapping[str, Any], *, condition: Optional[str] = None,
              names: Optional[Mapping[str, str]] = None, values: Optional[Mapping[str, Any]] = None) -> dict:
    return {"Delete": {"TableName": table_name(logical), "Key": serialize_item(key),
                       **_expression_args(condition, names, values)}}


def check_op(logical: str, key: Mapping[str, Any], condition: str, *,
             names: Optional[Mapping[str, str]] = None, values: Optional[Mapping[str, Any]] = None) -> dict:
    return {"ConditionCheck": {"TableName": table_name(logical), "Key": serialize_item(key),
                               **_expression_args(condition, names, values)}}


def transact_write(operations: Iterable[dict]) -> None:
    """Apply all operations atomically (all succeed or none do)."""
    ops = list(operations)
    if not ops:
        return
    if len(ops) > TRANSACT_LIMIT:
        raise ValueError(f"A transaction can contain at most {TRANSACT_LIMIT} operations.")
    _call("transact_write_items", TransactItems=ops)


# --- Pagination tokens ------------------------------------------------------

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _token_signature(key: bytes, context: str, payload: str) -> str:
    return _b64(hmac.new(key, f"{context}|{payload}".encode("utf-8"), hashlib.sha256).digest())


def encode_page_token(last_key: Optional[Mapping[str, Any]], *, key: bytes, context: str) -> Optional[str]:
    """Opaque token for ``last_key``, valid only for the same ``context``.

    ``context`` should identify the query (for example
    ``"admin-donors:<district_id>"``) so a token cannot be replayed against a
    different query. Returns ``None`` when there are no more pages.
    """
    if not last_key:
        return None
    if len(key) < 32:
        raise ValueError("Page token key is too short.")
    payload = _b64(json.dumps(dict(last_key), sort_keys=True, separators=(",", ":"), default=str).encode("utf-8"))
    return f"{payload}.{_token_signature(key, context, payload)}"


def decode_page_token(token: Optional[str], *, key: bytes, context: str) -> Optional[dict]:
    """Return the start key for ``token``, or raise ``ValidationError`` if it is invalid."""
    if token in (None, ""):
        return None
    invalid = ValidationError(fields={"page_token": "The page token is invalid or has expired."})
    if not isinstance(token, str) or len(token) > 2048 or token.count(".") != 1:
        raise invalid
    payload, signature = token.split(".")
    if not constant_time_equals(signature, _token_signature(key, context, payload)):
        raise invalid
    try:
        value = json.loads(_unb64(payload).decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise invalid from None
    if not isinstance(value, dict):
        raise invalid
    return value
