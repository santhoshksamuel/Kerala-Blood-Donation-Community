"""Donor search API (design 6.4, 9.1, 14.5; Req 8 and its Change 001 block).

==========================  ==========  =====================================
Route                       Auth        Response
==========================  ==========  =====================================
``POST /donors/search``     public      200 ``{results, notices,
                                        next_page_token, message?}``
==========================  ==========  =====================================

Public since Change 001: no seeker verification and no contact-reveal
limits. Abuse is limited by API Gateway throttling and the WAF per-IP rules.
Every page that shows contacts is audited before it is returned.
"""

from __future__ import annotations

import time
from typing import Any, Mapping

# Importing the reference repository registers stored platform settings with
# utils.config, so the radius settings use the configured values.
import repositories.reference_repository  # noqa: F401
from services import search_service
from utils.errors import NotFound
from utils.http import api_handler, json_response, parse_json_body

INTERNAL_FIELDS = ("_shown_donor_ids",)


def _search(event: Mapping[str, Any]) -> dict:
    result = search_service.search(parse_json_body(event), now=int(time.time()))
    for name in INTERNAL_FIELDS:
        result.pop(name, None)
    return json_response(200, result)


_ROUTES = {
    ("POST", "/donors/search"): _search,
}


@api_handler
def handler(event: Mapping[str, Any], context: Any) -> dict:
    route = _ROUTES.get((str(event.get("httpMethod", "")).upper(), str(event.get("resource", ""))))
    if route is None:
        raise NotFound()
    return route(event)
