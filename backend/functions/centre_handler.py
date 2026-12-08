"""Public blood centre directory API (design 5.6, 9.1, 9.2; Req 14, A-11).

====================================================================  ======  ===========================
Route                                                                 Auth    Response
====================================================================  ======  ===========================
``GET /centres?district_id=&taluk_id=&local_body_id=``                public  200 ``{results, notices,
``&radius_km=&origin_town_id=``                                               message?}``
====================================================================  ======  ===========================

Only verified centres are returned (task 10.1). The data is public and
non-personal, so browsers may cache a response for 60 seconds, the same
as the server-side cache of verified centres. Query parameters are checked
in ``centre_service`` (unknown parameters are rejected). Administrator centre
routes are added in task 11.5.
"""

from __future__ import annotations

from typing import Any, Mapping

# Importing the reference repository registers stored platform settings with
# utils.config, so radius settings use the configured values.
import repositories.reference_repository  # noqa: F401
from services import centre_service
from utils.errors import NotFound, ValidationError
from utils.http import api_handler, json_response

CACHE_HEADERS = {"Cache-Control": "public, max-age=60"}


def _query(event: Mapping[str, Any]) -> dict:
    params = event.get("queryStringParameters") or {}
    multi = event.get("multiValueQueryStringParameters") or {}
    repeated = sorted(k for k, values in multi.items() if isinstance(values, list) and len(values) > 1)
    if repeated:
        raise ValidationError(fields={k: "Send this parameter once." for k in repeated})
    # Empty values (e.g. "?taluk_id=") mean "not selected".
    return {k: v for k, v in params.items() if v not in (None, "")}


def _list(event: Mapping[str, Any]) -> dict:
    return json_response(200, centre_service.list_public(_query(event)), CACHE_HEADERS)


_ROUTES = {
    ("GET", "/centres"): _list,
}


@api_handler
def handler(event: Mapping[str, Any], context: Any) -> dict:
    route = _ROUTES.get((str(event.get("httpMethod", "")).upper(), str(event.get("resource", ""))))
    if route is None:
        raise NotFound()
    return route(event)
