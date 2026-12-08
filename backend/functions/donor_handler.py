"""Donor self-service API (design 9.1, 9.2; Req 2, 4, 7).

=================================  =========================================
Route                              Response
=================================  =========================================
``POST /donors``                   201 ``{profile, tokens}``: public registration
                                   with mobile + PIN (Change 001)
``GET /donors/me``                 200 profile
``PUT /donors/me``                 200 profile (partial, versioned)
``POST /donors/me/deactivate``     204
``PUT /donors/me/willingness-``    200 ``{willingness_locations, version}``
``locations``                      (replace whole list, versioned)
``POST /donors/me/donations``      201 ``{donation_id, donation_date,
                                   suppression_until}``
=================================  =========================================

All routes except ``POST /donors`` (public, Change 001): ``UserAuthorizer``
at API Gateway plus ``require_role`` here.
Administrators may also hold their own donor profile (design 7.3), so all
three roles are allowed. The donor is always the caller (``user_id`` from the
token); no route accepts a donor ID (Req 4.8).

Donors can report a donation but not edit or delete one (A-06); corrections
are administrator routes (task 11.6).
"""

from __future__ import annotations

import time
from typing import Any, Mapping

import repositories.reference_repository  # noqa: F401  (registers stored settings)
from services import donation_service, donor_service, willingness_service
from utils import rbac
from utils.errors import NotFound
from utils.http import api_handler, json_response, no_content, parse_json_body

ROLES = ("donor", "admin", "super_admin")


def _account(caller: rbac.Caller) -> Mapping[str, Any]:
    return caller.account


def _register(event: Mapping[str, Any], context: Any) -> dict:
    """Public registration (Change 001): no token; mobile number and PIN in the body."""
    identity = (event.get("requestContext") or {}).get("identity") or {}
    source_ip = identity.get("sourceIp") if isinstance(identity.get("sourceIp"), str) else None
    result = donor_service.register_public(parse_json_body(event), source_ip, now=int(time.time()))
    return json_response(201, result)


@rbac.require_role(*ROLES)
def _get(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, donor_service.get_own_profile(_account(caller)))


@rbac.require_role(*ROLES)
def _update(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, donor_service.update_own_profile(_account(caller), parse_json_body(event)))


@rbac.require_role(*ROLES)
def _deactivate(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    donor_service.deactivate_own_account(_account(caller), parse_json_body(event))
    return no_content()


@rbac.require_role(*ROLES)
def _replace_willingness(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, willingness_service.replace_for_donor(_account(caller), parse_json_body(event)))


@rbac.require_role(*ROLES)
def _report_donation(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(201, donation_service.report_own(_account(caller), parse_json_body(event)))


ROUTES = {
    ("POST", "/donors"): _register,
    ("POST", "/donors/me/donations"): _report_donation,
    ("GET", "/donors/me"): _get,
    ("PUT", "/donors/me"): _update,
    ("POST", "/donors/me/deactivate"): _deactivate,
    ("PUT", "/donors/me/willingness-locations"): _replace_willingness,
}


@api_handler
def handler(event: Mapping[str, Any], context: Any) -> dict:
    route = ROUTES.get((str(event.get("httpMethod", "")).upper(), str(event.get("resource", ""))))
    if route is None:
        raise NotFound()
    return route(event, context)
