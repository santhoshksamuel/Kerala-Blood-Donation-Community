"""Super administrator API (design 7.8, 9.1, 14.2; Req 18 and its Change 001 block).

===========================  ==================================================
Route                        Service
===========================  ==================================================
``GET  /admin/settings``     ``settings_service.get_platform_settings``
``PUT  /admin/settings``     ``settings_service.update_platform_settings``
===========================  ==================================================

Every route: ``UserAuthorizer`` at API Gateway and
``require_role("super_admin")`` here; other roles get 403, audited as
``ACCESS_DENIED`` (``utils.rbac``).

The administrator-management routes (``/admin/users*``) were removed by
Change 001: there is one administrator account, whose password is set with
``scripts/set_admin_password.py``.
"""

from __future__ import annotations

from typing import Any, Mapping

# Importing the reference repository registers stored platform settings with
# utils.config.
import repositories.reference_repository  # noqa: F401
from services import settings_service
from utils import rbac
from utils.errors import NotFound
from utils.http import api_handler, json_response, parse_json_body


def _acct(caller: rbac.Caller) -> dict:
    return {**caller.account, "user_id": caller.user_id, "role": caller.role}


@rbac.require_role("super_admin")
def _get_settings(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, settings_service.get_platform_settings(_acct(caller)))


@rbac.require_role("super_admin")
def _put_settings(event: Mapping[str, Any], context: Any, caller: rbac.Caller) -> dict:
    return json_response(200, settings_service.update_platform_settings(_acct(caller), parse_json_body(event)))


ROUTES = {
    ("GET", "/admin/settings"): _get_settings,
    ("PUT", "/admin/settings"): _put_settings,
}


@api_handler
def handler(event: Mapping[str, Any], context: Any) -> dict:
    route = ROUTES.get((str(event.get("httpMethod", "")).upper(), str(event.get("resource", ""))))
    if route is None:
        raise NotFound()
    return route(event, context)
