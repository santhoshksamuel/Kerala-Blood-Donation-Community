"""HS256 JSON Web Tokens with strict validation (design 7.1, 7.2; Req 3.4, 3.5).

Standard library only (DD-08). Keys come from the ``kbdc/<env>/jwt-keys``
secret in its flat format (task 1.3)::

    {"current_kid": "k1", "current_key": "...", "previous_kid": "k0", "previous_key": "..."}

New tokens are always signed with the current key. Tokens signed with the
previous key are still accepted, so rotation does not log users out.

``decode`` rejects a token unless all of these hold:

- at most 2048 characters, exactly three base64url segments;
- header is a JSON object with ``alg == "HS256"`` (``none`` and every other
  algorithm are refused), optional ``typ == "JWT"``, a known ``kid`` and no
  ``crit`` extensions;
- the HMAC-SHA256 signature matches (constant-time comparison);
- payload is a JSON object with no duplicate keys;
- ``iss``, ``aud`` and the token-type claim ``typ`` match exactly;
- ``exp``, ``nbf`` and ``iat`` are integers; ``exp`` is in the future and
  ``nbf`` / ``iat`` are not in the future, allowing 30 seconds of clock skew;
- ``jti`` is present.

Any failure raises ``utils.errors.Unauthenticated`` (HTTP 401). The reason is
available on ``error.reason`` for logging and is never sent to the client.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from utils.crypto import constant_time_equals, generate_token
from utils.errors import Unauthenticated

ALGORITHM = "HS256"
MAX_TOKEN_LENGTH = 2048
CLOCK_SKEW_SECONDS = 30
MIN_KEY_LENGTH = 32

_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class TokenError(Unauthenticated):
    """Invalid token. ``reason`` is for logs only."""

    def __init__(self, reason: str) -> None:
        super().__init__()
        self.reason = reason


@dataclass(frozen=True)
class SigningKeys:
    current_kid: str
    keys: Mapping[str, bytes]

    @classmethod
    def from_secret(cls, secret: Mapping[str, Any]) -> "SigningKeys":
        """Build from the jwt-keys secret. Raises ``ValueError`` if malformed."""
        keys: Dict[str, bytes] = {}
        for prefix in ("current", "previous"):
            kid = secret.get(f"{prefix}_kid")
            key = secret.get(f"{prefix}_key")
            if kid is None and key is None:
                continue
            if not isinstance(kid, str) or not kid or not isinstance(key, str) or len(key) < MIN_KEY_LENGTH:
                raise ValueError(f"jwt-keys secret has an invalid {prefix} key.")
            keys[kid] = key.encode("utf-8")
        current_kid = secret.get("current_kid")
        if current_kid not in keys:
            raise ValueError("jwt-keys secret has no current key.")
        return cls(current_kid=current_kid, keys=keys)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not _SEGMENT_RE.match(segment):
        raise TokenError("bad_encoding")
    padded = segment + "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(padded)
    except (binascii.Error, ValueError):
        raise TokenError("bad_encoding") from None


def _no_duplicates(pairs: list) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise TokenError("duplicate_claim")
        result[key] = value
    return result


def _json_segment(segment: str) -> dict:
    try:
        value = json.loads(_b64url_decode(segment).decode("utf-8"), object_pairs_hook=_no_duplicates)
    except TokenError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise TokenError("bad_json") from None
    if not isinstance(value, dict):
        raise TokenError("bad_json")
    return value


def _sign(key: bytes, signing_input: bytes) -> bytes:
    return hmac.new(key, signing_input, hashlib.sha256).digest()


def encode(claims: Mapping[str, Any], keys: SigningKeys) -> str:
    """Sign ``claims`` with the current key."""
    header = {"alg": ALGORITHM, "typ": "JWT", "kid": keys.current_kid}
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(dict(claims), separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = _sign(keys.keys[keys.current_kid], signing_input)
    return f"{header_b64}.{payload_b64}.{_b64url_encode(signature)}"


def issue(
    keys: SigningKeys,
    *,
    issuer: str,
    audience: str,
    token_type: str,
    ttl_seconds: int,
    claims: Optional[Mapping[str, Any]] = None,
    now: Optional[int] = None,
) -> str:
    """Create a token with ``iss``, ``aud``, ``typ``, ``iat``, ``nbf``, ``exp`` and ``jti`` set."""
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be a positive integer.")
    reserved = {"iss", "aud", "typ", "iat", "nbf", "exp", "jti"}
    extra = dict(claims or {})
    if reserved & set(extra):
        raise ValueError("Reserved claims cannot be overridden.")
    issued_at = int(time.time()) if now is None else int(now)
    payload = {
        **extra,
        "iss": issuer,
        "aud": audience,
        "typ": token_type,
        "iat": issued_at,
        "nbf": issued_at,
        "exp": issued_at + ttl_seconds,
        "jti": generate_token(16),
    }
    return encode(payload, keys)


def _int_claim(payload: Mapping[str, Any], name: str) -> int:
    value = payload.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise TokenError(f"bad_{name}")
    return value


def decode(
    token: Any,
    keys: SigningKeys,
    *,
    issuer: str,
    audience: str,
    token_type: str,
    now: Optional[int] = None,
    leeway: int = CLOCK_SKEW_SECONDS,
) -> dict:
    """Validate ``token`` and return its claims, or raise ``TokenError``."""
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LENGTH:
        raise TokenError("bad_length")
    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        raise TokenError("bad_structure")
    header_b64, payload_b64, signature_b64 = parts

    header = _json_segment(header_b64)
    if header.get("alg") != ALGORITHM:
        raise TokenError("bad_alg")
    if "typ" in header and header["typ"] != "JWT":
        raise TokenError("bad_header_typ")
    if "crit" in header:
        raise TokenError("unsupported_crit")
    kid = header.get("kid")
    if not isinstance(kid, str) or kid not in keys.keys:
        raise TokenError("unknown_kid")

    expected = _sign(keys.keys[kid], f"{header_b64}.{payload_b64}".encode("ascii"))
    if not constant_time_equals(expected, _b64url_decode(signature_b64)):
        raise TokenError("bad_signature")

    payload = _json_segment(payload_b64)
    if payload.get("iss") != issuer:
        raise TokenError("bad_iss")
    if payload.get("aud") != audience:
        raise TokenError("bad_aud")
    if payload.get("typ") != token_type:
        raise TokenError("bad_typ")

    current = int(time.time()) if now is None else int(now)
    exp = _int_claim(payload, "exp")
    nbf = _int_claim(payload, "nbf")
    iat = _int_claim(payload, "iat")
    if current >= exp + leeway:
        raise TokenError("expired")
    if nbf > current + leeway:
        raise TokenError("not_yet_valid")
    if iat > current + leeway:
        raise TokenError("issued_in_future")
    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti:
        raise TokenError("missing_jti")
    return payload


def bearer_token(authorization_header: Any) -> str:
    """Extract the token from an ``Authorization: Bearer <token>`` header."""
    if not isinstance(authorization_header, str):
        raise TokenError("missing_header")
    scheme, _, token = authorization_header.strip().partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise TokenError("bad_scheme")
    return token.strip()
