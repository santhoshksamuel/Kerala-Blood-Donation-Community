"""Auth API (design 9.1, 9.2, 14.2; Req 3 and its Change 001 block).

==========================  ==========  =================================
Route                       Auth        Response
==========================  ==========  =================================
``POST /auth/pin``          public      200 tokens + role + profile flag
``POST /auth/admin``        public      200 administrator tokens (role super_admin)
``POST /auth/refresh``      public      200 new tokens
``POST /auth/logout``       user        204
==========================  ==========  =================================

The WhatsApp OTP routes were removed by Change 001.

Bodies are validated twice: by API Gateway request models (shape, types,
lengths, no extra properties) and here (same rules plus normalisation).
The PIN route also has stricter API Gateway method throttling, the WAF auth
rate rule and application rate limits with lockout (design 14.3).
"""

from __future__ import annotations

import time
from typing import Any, Mapping, Optional

# Importing the reference repository registers stored platform settings with
# utils.config.
import repositories.reference_repository  # noqa: F401
from services import auth_service
from utils import rbac, validation as v
from utils.errors import NotFound
from utils.http import api_handler, json_response, no_content, parse_json_body

PIN_LOGIN = {"mobile": v.Field(v.string(1, 32)), "pin": v.Field(v.string(1, 10))}


def _password(value: Any) -> str:
    """The password exactly as typed (``v.string`` would collapse spaces)."""
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        raise v.FieldError("Enter the password.")
    return value


ADMIN_LOGIN = {"username": v.Field(v.string(1, 64)), "password": v.Field(_password)}
REFRESH = {"refresh_token": v.Field(v.string(1, 256))}
LOGOUT = {"refresh_token": v.Field(v.string(1, 256), required=False)}


def _source_ip(event: Mapping[str, Any]) -> Optional[str]:
    identity = (event.get("requestContext") or {}).get("identity") or {}
    ip = identity.get("sourceIp")
    return ip if isinstance(ip, str) else None


def _now() -> int:
    return int(time.time())


def _pin_login(event: Mapping[str, Any]) -> dict:
    body = v.validate(parse_json_body(event), PIN_LOGIN)
    return json_response(200, auth_service.pin_login(body["mobile"], body["pin"], _source_ip(event), now=_now()))


def _admin_login(event: Mapping[str, Any]) -> dict:
    body = v.validate(parse_json_body(event), ADMIN_LOGIN)
    result = auth_service.admin_login(body["username"], body["password"], _source_ip(event), now=_now())
    return json_response(200, result)


def _refresh(event: Mapping[str, Any]) -> dict:
    body = v.validate(parse_json_body(event), REFRESH)
    return json_response(200, auth_service.refresh(body["refresh_token"], now=_now()))


@rbac.require_role("donor", "admin", "super_admin")
def _logout(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    raw = parse_json_body(event, required=False)
    body = v.validate(raw, LOGOUT) if raw else {}
    auth_service.logout(caller.user_id, caller.role, body.get("refresh_token"), now=_now())
    return no_content()


_ROUTES = {
    ("POST", "/auth/pin"): lambda e, c: _pin_login(e),
    ("POST", "/auth/admin"): lambda e, c: _admin_login(e),
    ("POST", "/auth/refresh"): lambda e, c: _refresh(e),
    ("POST", "/auth/logout"): _logout,
}


@api_handler
def handler(event: Mapping[str, Any], context: Any) -> dict:
    route = _ROUTES.get((str(event.get("httpMethod", "")).upper(), str(event.get("resource", ""))))
    if route is None:
        raise NotFound()
    return route(event, context)
