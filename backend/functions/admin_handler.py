"""Administrator API (design 7.3, 9.1, 9.2; Req 1.2, 1.5, 12, 16, 17, 19).

==================================================  =====================================================
Route                                               Service
==================================================  =====================================================
``GET  /admin/donors``                              ``admin_service.search_donors`` (district / mobile)
``GET  /admin/donors/{id}``                         ``admin_service.view_donor`` (audited)
``PUT  /admin/donors/{id}``                         ``correct_donor``, or ``set_donor_status`` when the
                                                    body has ``account_status``
``DELETE /admin/donors/{id}``                       ``admin_service.delete_donor`` (Change 003, permanent)
``PUT  /admin/donors/{id}/coordinates``             ``admin_service.set_coordinates``
``POST /admin/donors/{id}/donations``               ``donation_service.admin_record``
``PUT  /admin/donors/{id}/donations/{donationId}``  ``donation_service.admin_update`` (correct / void)
``GET  /admin/reference/{type}``                    ``reference_service.admin_list`` (incl. inactive)
``POST /admin/reference/{type}``                    ``reference_service.admin_create``
``PUT  /admin/reference/{type}/{id}``               ``reference_service.admin_update``
``GET  /admin/audit``                               ``audit_service.query_events``
``GET  /admin/centres``                             ``centre_service.list_for_admin`` (any status)
``POST /admin/centres``                             ``centre_service.create_centre`` (starts pending)
``PUT  /admin/centres/{id}``                        ``centre_service.update_centre`` (edit / verify)
==================================================  =====================================================

Every route: ``UserAuthorizer`` at API Gateway and
``require_role("admin", "super_admin")`` here. A donor (or a stale or
inactive token) is refused with 401/403 and the attempt is audited as
``ACCESS_DENIED`` (``utils.rbac``). Identifiers come from the path; the
acting administrator always comes from the token. Centre routes were added in
task 11.5; super-administrator routes come in group 12.
"""

from __future__ import annotations

import time
from typing import Any, Mapping

# Importing the reference repository registers stored platform settings with
# utils.config (residence-coordinate switch, directions hosts, limits).
import repositories.reference_repository  # noqa: F401
from services import admin_service, audit_service, centre_service, donation_service, reference_service
from utils import rbac
from utils.errors import NotFound, ValidationError
from utils.http import api_handler, json_response, parse_json_body

STAFF = ("admin", "super_admin")
STATUS_FIELDS = {"account_status", "reason", "version"}


def _path(event: Mapping[str, Any], name: str) -> str:
    value = (event.get("pathParameters") or {}).get(name)
    if not isinstance(value, str) or not value or len(value) > 128:
        raise NotFound()
    return value


def _query(event: Mapping[str, Any]) -> dict:
    params = event.get("queryStringParameters") or {}
    multi = event.get("multiValueQueryStringParameters") or {}
    repeated = sorted(k for k, values in multi.items() if isinstance(values, list) and len(values) > 1)
    if repeated:
        raise ValidationError(fields={k: "Send this parameter once." for k in repeated})
    return {k: v for k, v in params.items() if v not in (None, "")}


def _acct(caller: rbac.Caller) -> dict:
    return {**caller.account, "user_id": caller.user_id, "role": caller.role}


@rbac.require_role(*STAFF)
def _search_donors(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, admin_service.search_donors(_acct(caller), _query(event)))


@rbac.require_role(*STAFF)
def _view_donor(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, admin_service.view_donor(_acct(caller), _path(event, "id")))


@rbac.require_role(*STAFF)
def _update_donor(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    body = parse_json_body(event)
    donor_id = _path(event, "id")
    if isinstance(body, Mapping) and "account_status" in body:
        extra = set(body) - STATUS_FIELDS
        if extra:
            raise ValidationError(fields={k: "Change the account status on its own." for k in sorted(extra)})
        payload = {"status": body.get("account_status"), "reason": body.get("reason"), "version": body.get("version")}
        return json_response(200, admin_service.set_donor_status(_acct(caller), donor_id, payload))
    return json_response(200, admin_service.correct_donor(_acct(caller), donor_id, body))


@rbac.require_role(*STAFF)
def _coordinates(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, admin_service.set_coordinates(_acct(caller), _path(event, "id"), parse_json_body(event)))


@rbac.require_role(*STAFF)
def _reset_pin(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, admin_service.reset_pin(_acct(caller), _path(event, "id"), parse_json_body(event)))


@rbac.require_role(*STAFF)
def _delete_donor(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, admin_service.delete_donor(_acct(caller), _path(event, "id"), parse_json_body(event)))


@rbac.require_role(*STAFF)
def _record_donation(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(201, donation_service.admin_record(_acct(caller), _path(event, "id"), parse_json_body(event)))


@rbac.require_role(*STAFF)
def _update_donation(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    result = donation_service.admin_update(_acct(caller), _path(event, "id"), _path(event, "donationId"),
                                           parse_json_body(event))
    return json_response(200, result)


@rbac.require_role(*STAFF)
def _list_reference(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, reference_service.admin_list(_acct(caller), _path(event, "type"), _query(event)))


@rbac.require_role(*STAFF)
def _create_reference(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(201, reference_service.admin_create(_acct(caller), _path(event, "type"), parse_json_body(event)))


@rbac.require_role(*STAFF)
def _update_reference(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    result = reference_service.admin_update(_acct(caller), _path(event, "type"), _path(event, "id"), parse_json_body(event))
    return json_response(200, result)


@rbac.require_role(*STAFF)
def _audit(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, audit_service.query_events(_acct(caller), _query(event), now=int(time.time())))


@rbac.require_role(*STAFF)
def _list_centres(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, centre_service.list_for_admin(_acct(caller), _query(event), now=int(time.time())))


@rbac.require_role(*STAFF)
def _create_centre(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(201, centre_service.create_centre(_acct(caller), parse_json_body(event)))


@rbac.require_role(*STAFF)
def _update_centre(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, centre_service.update_centre(_acct(caller), _path(event, "id"), parse_json_body(event)))


ROUTES = {
    ("GET", "/admin/centres"): _list_centres,
    ("POST", "/admin/centres"): _create_centre,
    ("PUT", "/admin/centres/{id}"): _update_centre,
    ("GET", "/admin/donors"): _search_donors,
    ("GET", "/admin/donors/{id}"): _view_donor,
    ("PUT", "/admin/donors/{id}"): _update_donor,
    ("DELETE", "/admin/donors/{id}"): _delete_donor,
    ("PUT", "/admin/donors/{id}/coordinates"): _coordinates,
    ("PUT", "/admin/donors/{id}/pin"): _reset_pin,
    ("POST", "/admin/donors/{id}/donations"): _record_donation,
    ("PUT", "/admin/donors/{id}/donations/{donationId}"): _update_donation,
    ("GET", "/admin/reference/{type}"): _list_reference,
    ("POST", "/admin/reference/{type}"): _create_reference,
    ("PUT", "/admin/reference/{type}/{id}"): _update_reference,
    ("GET", "/admin/audit"): _audit,
}


@api_handler
def handler(event: Mapping[str, Any], context: Any) -> dict:
    route = ROUTES.get((str(event.get("httpMethod", "")).upper(), str(event.get("resource", ""))))
    if route is None:
        raise NotFound()
    return route(event, context)
