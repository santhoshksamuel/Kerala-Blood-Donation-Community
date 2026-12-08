"""Public reference data API (design 9.1; Req 16.1, 16.2, 20.4).

==================================================  ===========================
Route                                               Returns
==================================================  ===========================
``GET /reference/districts``                        ``{"items": [{id, name}]}``
``GET /reference/taluks?district_id=``              ``{"items": [{id, name}]}``
``GET /reference/local-bodies?district_id=[&taluk_id=]``  ``{"items": [{id, name, type}]}``
``GET /reference/towns?local_body_id=``             ``{"items": [{id, name}]}``
``GET /reference/blood-groups``                     ``{"items": [{code, label}]}``
``GET /reference/questionnaire``                    ``{"questionnaire": {...} | null}``
==================================================  ===========================

No authorizer. Only active values are returned. The data is public and
non-personal, so responses may be cached by browsers for 5 minutes.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

import repositories.reference_repository  # noqa: F401  (registers stored settings)
from services import reference_service as rs
from utils import validation as v
from utils.errors import NotFound, ValidationError
from utils.http import api_handler, json_response

CACHE_HEADERS = {"Cache-Control": "public, max-age=300"}


def _query(event: Mapping[str, Any], name: str, *, required: bool) -> Optional[str]:
    params = event.get("queryStringParameters") or {}
    value = params.get(name)
    if value in (None, ""):
        if required:
            raise ValidationError(fields={name: "This parameter is required."})
        return None
    try:
        return v.ref_id()(value)
    except v.FieldError as exc:
        raise ValidationError(fields={name: exc.message}) from None


def _items(items: list) -> dict:
    return json_response(200, {"items": items}, CACHE_HEADERS)


_ROUTES = {
    "/reference/districts": lambda e: _items(rs.districts()),
    "/reference/taluks": lambda e: _items(rs.taluks(_query(e, "district_id", required=True))),
    "/reference/local-bodies": lambda e: _items(rs.local_bodies(_query(e, "district_id", required=True),
                                                                _query(e, "taluk_id", required=False))),
    "/reference/towns": lambda e: _items(rs.towns(_query(e, "local_body_id", required=True))),
    "/reference/blood-groups": lambda e: _items(rs.blood_groups()),
    "/reference/questionnaire": lambda e: json_response(200, {"questionnaire": rs.active_questionnaire()}, CACHE_HEADERS),
}


@api_handler
def handler(event: Mapping[str, Any], context: Any) -> dict:
    if str(event.get("httpMethod", "")).upper() != "GET":
        raise NotFound()
    route = _ROUTES.get(str(event.get("resource", "")))
    if route is None:
        raise NotFound()
    return route(event)
