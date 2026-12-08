"""Input validation (design 5.7; Req 2.4, 2.5, 21.6).

Two layers:

1. Field validators: callables that take a raw value and return the cleaned
   value, or raise ``FieldError`` with a user-facing message. Built with the
   factory functions below (``string``, ``mobile``, ``pin_code``, ...).

2. ``validate(data, schema)``: applies a ``{field: Field}`` schema to a JSON
   object, rejects unknown fields (A-17), and raises ``ValidationError`` with a
   ``field -> message`` map covering every problem at once. Nested objects and
   lists report paths such as ``willingness_locations[1].taluk_id``.

Reference-data checks (does this district exist? does this taluk belong to
it?) need the database and live in ``services/reference_service.py``.
"""

from __future__ import annotations

import math
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Sequence, Union
from urllib.parse import urlsplit

from utils.errors import ValidationError

Validator = Callable[[Any], Any]

# Kerala bounding box used to reject obviously wrong coordinates (design 5.5).
KERALA_LAT_RANGE = (8.0, 13.0)
KERALA_LNG_RANGE = (74.5, 77.5)

REQUIRED_MESSAGE = "This field is required."
UNKNOWN_MESSAGE = "Unknown field."


class FieldError(Exception):
    """A single field failed validation. ``message`` is shown to the user."""

    def __init__(self, message: str, errors: Optional[Dict[str, str]] = None) -> None:
        super().__init__(message)
        self.message = message
        # Nested errors keyed by sub-path (used by ``obj`` and ``list_of``).
        self.errors = errors


@dataclass(frozen=True)
class Field:
    validator: Validator
    required: bool = True
    nullable: bool = False


# --- Schema application -----------------------------------------------------

def _collect(data: Any, schema: Mapping[str, Field], *, partial: bool, allow_unknown: bool) -> tuple:
    if not isinstance(data, Mapping):
        return None, {"": "Must be an object."}
    errors: Dict[str, str] = {}
    cleaned: Dict[str, Any] = {}
    if not allow_unknown:
        for key in data:
            if key not in schema:
                errors[str(key)] = UNKNOWN_MESSAGE
    for name, field in schema.items():
        if name not in data:
            if field.required and not partial:
                errors[name] = REQUIRED_MESSAGE
            continue
        value = data[name]
        if value is None:
            if field.nullable:
                cleaned[name] = None
            else:
                errors[name] = REQUIRED_MESSAGE
            continue
        try:
            cleaned[name] = field.validator(value)
        except FieldError as exc:
            if exc.errors:
                for sub, message in exc.errors.items():
                    errors[f"{name}{sub}" if sub.startswith("[") else f"{name}.{sub}"] = message
            else:
                errors[name] = exc.message
    return cleaned, errors


def validate(
    data: Any,
    schema: Mapping[str, Field],
    *,
    partial: bool = False,
    allow_unknown: bool = False,
) -> dict:
    """Validate ``data`` against ``schema`` and return the cleaned values.

    ``partial=True`` (for updates) skips missing required fields but still
    validates any field that is present. Raises ``ValidationError`` with every
    field error.
    """
    cleaned, errors = _collect(data, schema, partial=partial, allow_unknown=allow_unknown)
    if errors:
        raise ValidationError(fields=errors)
    if partial and not cleaned:
        raise ValidationError("Provide at least one field to change.")
    return cleaned


def obj(schema: Mapping[str, Field], *, allow_unknown: bool = False) -> Validator:
    """Validator for a nested JSON object."""

    def check(value: Any) -> dict:
        cleaned, errors = _collect(value, schema, partial=False, allow_unknown=allow_unknown)
        if errors:
            if "" in errors:
                raise FieldError(errors[""])
            raise FieldError("Some values are invalid.", errors)
        return cleaned

    return check


def list_of(item: Validator, *, min_items: int = 0, max_items: int = 100, unique: bool = False) -> Validator:
    """Validator for a JSON array whose items all pass ``item``."""

    def check(value: Any) -> list:
        if not isinstance(value, list):
            raise FieldError("Must be a list.")
        if len(value) < min_items:
            raise FieldError(f"Add at least {min_items}." if min_items > 1 else "Add at least one.")
        if len(value) > max_items:
            raise FieldError(f"Add no more than {max_items}.")
        cleaned: list = []
        errors: Dict[str, str] = {}
        for index, raw in enumerate(value):
            if raw is None:
                errors[f"[{index}]"] = REQUIRED_MESSAGE
                continue
            try:
                cleaned.append(item(raw))
            except FieldError as exc:
                if exc.errors:
                    for sub, message in exc.errors.items():
                        errors[f"[{index}].{sub}"] = message
                else:
                    errors[f"[{index}]"] = exc.message
        if errors:
            raise FieldError("Some items are invalid.", errors)
        if unique:
            seen = set()
            for index, entry in enumerate(cleaned):
                marker = repr(sorted(entry.items())) if isinstance(entry, dict) else repr(entry)
                if marker in seen:
                    raise FieldError("Remove duplicate entries.", {f"[{index}]": "Duplicate entry."})
                seen.add(marker)
        return cleaned

    return check


# --- Basic types ------------------------------------------------------------

def _strip_controls(text: str) -> str:
    """Replace control characters (including newlines) with spaces and collapse whitespace."""
    replaced = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in text)
    return re.sub(r"\s+", " ", replaced).strip()


def string(
    min_len: int = 0,
    max_len: int = 255,
    *,
    pattern: Optional[str] = None,
    message: Optional[str] = None,
) -> Validator:
    """Text field: control characters removed, whitespace collapsed, length checked."""
    compiled = re.compile(pattern) if pattern else None

    def check(value: Any) -> str:
        if not isinstance(value, str):
            raise FieldError("Must be text.")
        cleaned = _strip_controls(unicodedata.normalize("NFC", value))
        if len(cleaned) < min_len:
            raise FieldError(REQUIRED_MESSAGE if min_len == 1 or not cleaned else f"Enter at least {min_len} characters.")
        if len(cleaned) > max_len:
            raise FieldError(f"Enter no more than {max_len} characters.")
        if compiled and not compiled.fullmatch(cleaned):
            raise FieldError(message or "The format is not valid.")
        return cleaned

    return check


def integer(min_value: Optional[int] = None, max_value: Optional[int] = None) -> Validator:
    def check(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            else:
                raise FieldError("Must be a whole number.")
        if min_value is not None and value < min_value:
            raise FieldError(f"Must be at least {min_value}.")
        if max_value is not None and value > max_value:
            raise FieldError(f"Must be no more than {max_value}.")
        return value

    return check


def number(min_value: Optional[float] = None, max_value: Optional[float] = None) -> Validator:
    def check(value: Any) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise FieldError("Must be a number.")
        if min_value is not None and value < min_value:
            raise FieldError(f"Must be at least {min_value}.")
        if max_value is not None and value > max_value:
            raise FieldError(f"Must be no more than {max_value}.")
        return float(value)

    return check


def boolean() -> Validator:
    def check(value: Any) -> bool:
        if not isinstance(value, bool):
            raise FieldError("Must be true or false.")
        return value

    return check


def enum(values: Iterable[Any], message: str = "Choose one of the listed options.") -> Validator:
    allowed = tuple(values)

    def check(value: Any) -> Any:
        # bool must not match 0/1 in a numeric enum.
        if isinstance(value, bool) and not any(isinstance(v, bool) for v in allowed):
            raise FieldError(message)
        if value not in allowed:
            raise FieldError(message)
        return value

    return check


# --- Domain fields (design 5.7) ---------------------------------------------

_MOBILE_DIGITS_RE = re.compile(r"^(?:\+91|91|0)?([6-9]\d{9})$")


def normalise_mobile(value: Any) -> str:
    """Return the Indian mobile number in E.164 (``+91XXXXXXXXXX``).

    Accepts ``9876543210``, ``+919876543210``, ``919876543210``,
    ``09876543210``, with optional spaces or hyphens. Raises ``FieldError``.
    """
    if not isinstance(value, str):
        raise FieldError("Enter a 10-digit Indian mobile number.")
    compact = re.sub(r"[\s-]", "", value.strip())
    match = _MOBILE_DIGITS_RE.fullmatch(compact)
    if not match:
        raise FieldError("Enter a 10-digit Indian mobile number.")
    return "+91" + match.group(1)


def mobile() -> Validator:
    return normalise_mobile


def indian_phone() -> Validator:
    """Centre phone numbers: mobile, or landline with STD code (10 digits after +91)."""

    def check(value: Any) -> str:
        if not isinstance(value, str):
            raise FieldError("Enter a phone number with STD code, for example 0484 2000000.")
        compact = re.sub(r"[\s()-]", "", value.strip())
        match = re.fullmatch(r"(?:\+91|91|0)?([1-9]\d{9})", compact)
        if not match:
            raise FieldError("Enter a phone number with STD code, for example 0484 2000000.")
        return "+91" + match.group(1)

    return check


def pin_code() -> Validator:
    return string(6, 6, pattern=r"[1-9][0-9]{5}", message="Enter a 6-digit PIN code.")


# Latin letters (incl. accented), Malayalam block, ZWNJ/ZWJ (used in
# Malayalam spelling), spaces, full stop, apostrophe and hyphen.
_NAME_RE = r"[A-Za-z\u00C0-\u024F\u0D00-\u0D7F\u200C\u200D .'\-]+"


def full_name() -> Validator:
    base = string(2, 100, pattern=_NAME_RE, message="Use letters, spaces, full stops, apostrophes or hyphens only.")

    def check(value: Any) -> str:
        cleaned = base(value)
        if not any(ch.isalpha() for ch in cleaned):
            raise FieldError("Enter a name.")
        return cleaned

    return check


def address() -> Validator:
    return string(5, 300)


def iso_date() -> Validator:
    """``YYYY-MM-DD`` calendar date. Business rules (not in future) are applied by callers."""

    def check(value: Any) -> date:
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise FieldError("Enter a date as YYYY-MM-DD.")
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise FieldError("Enter a valid date.") from None

    return check


def latitude() -> Validator:
    low, high = KERALA_LAT_RANGE

    def check(value: Any) -> float:
        try:
            return number(low, high)(value)
        except FieldError:
            raise FieldError(f"Latitude must be within Kerala ({low} to {high}).") from None

    return check


def longitude() -> Validator:
    low, high = KERALA_LNG_RANGE

    def check(value: Any) -> float:
        try:
            return number(low, high)(value)
        except FieldError:
            raise FieldError(f"Longitude must be within Kerala ({low} to {high}).") from None

    return check


def https_url(allowed_hosts: Union[Sequence[str], Callable[[], Sequence[str]]], max_len: int = 2048) -> Validator:
    """HTTPS URL whose host is in ``allowed_hosts`` (a list, or a callable read at check time)."""

    def check(value: Any) -> str:
        if not isinstance(value, str) or not value or len(value) > max_len:
            raise FieldError("Enter a valid HTTPS link.")
        if any(unicodedata.category(ch) in ("Cc", "Zs") for ch in value):
            raise FieldError("Enter a valid HTTPS link.")
        try:
            parts = urlsplit(value)
            port = parts.port
        except ValueError:
            raise FieldError("Enter a valid HTTPS link.") from None
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
            raise FieldError("Enter a valid HTTPS link.")
        if port not in (None, 443):
            raise FieldError("Enter a valid HTTPS link.")
        hosts = allowed_hosts() if callable(allowed_hosts) else allowed_hosts
        if parts.hostname.lower() not in {h.lower() for h in hosts}:
            raise FieldError("Use a link from an approved map provider.")
        return value

    return check


_REF_ID_RE = r"[a-z0-9][a-z0-9_-]{0,63}"


def ref_id() -> Validator:
    """Reference-data identifier (district, taluk, local body, town, blood group code)."""

    def check(value: Any) -> str:
        if not isinstance(value, str) or not re.fullmatch(_REF_ID_RE, value, flags=re.IGNORECASE):
            raise FieldError("Choose a value from the list.")
        return value

    return check


def uuid_str() -> Validator:
    def check(value: Any) -> str:
        if not isinstance(value, str):
            raise FieldError("Invalid identifier.")
        try:
            parsed = uuid.UUID(value)
        except ValueError:
            raise FieldError("Invalid identifier.") from None
        if str(parsed) != value.lower():
            raise FieldError("Invalid identifier.")
        return str(parsed)

    return check
