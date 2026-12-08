"""Donor search (design 5.5, 6.4, 6.5, 14.5; Req 8, 9, 13.4 and the Change 001 blocks).

This module is the single place that decides who appears in a search and
what a seeker sees. Since Change 001 the search is public: no seeker
verification and no contact-reveal limits. Abuse is limited by API Gateway
throttling and WAF per-IP rules (design 14.5, 14.7).

Who appears (``donor_service.is_searchable``, design 6.4): account active,
available, listing and contact consent granted, and not in a cooldown
(searchable again on the ``suppression_until`` date itself, A-09).

Ranking (design 6.5, BR-005):

==========  ===================================================  ===========
Tier        Match                                                Order
==========  ===================================================  ===========
radius      verified coordinates within the radius               by distance
town        willingness town equals the selected town            shuffled
local_body  same local body (donor's town differs or is "any")   shuffled
taluk       same taluk                                           shuffled
district    same district                                        shuffled
==========  ===================================================  ===========

A donor with several matching locations appears once, under the best match.
Within an area tier the order is shuffled with ``HMAC(seed, donor_id)``. The
``seed`` is random per search and carried in the page token, so the order is
stable while the seeker pages through results (OD-22). It uses no donor
attributes, so it is not predictive ranking (Req 23).

What a seeker sees (Req 8.7, 8.8): name, phone, matched area label, match
type (``radius`` or ``area``) and, for radius matches only, a distance band
("under 5 km", "about 15 km"). Never the donor ID, address, PIN, coordinates,
questionnaire, donations, consent records or blood-group code.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from repositories import donor_locations_repository as locs
from services import donor_service
from utils.crypto import hmac_sha256_hex
from utils.geo import distance_band

AREA_TIERS = ("town", "local_body", "taluk", "district")  # most specific first
TIER_RANK = {"radius": 0, "town": 1, "local_body": 2, "taluk": 3, "district": 4}
RESULT_FIELDS = ("name", "phone", "area", "match", "distance")
NO_RESULTS_MESSAGE = "No donors are available for this search right now. Try a wider area or check back later."


@dataclass(frozen=True)
class AreaCriteria:
    """The area a seeker selected. ``district_id`` is required; the rest narrow it."""

    district_id: str
    taluk_id: Optional[str] = None
    local_body_id: Optional[str] = None
    town_id: Optional[str] = None


@dataclass
class Candidate:
    """One donor's best match (internal; never returned as is)."""

    donor_id: str
    tier: str
    area_label: str
    distance_km: Optional[float] = None


def area_tier(item: Mapping[str, Any], criteria: AreaCriteria) -> Optional[str]:
    """How specifically a willingness location matches the selected area, or ``None``.

    The location must be in the selected district. Each further level the
    seeker selected must also match for the more specific tier; the first
    mismatch stops the comparison. A location without a town ("any town in
    the local body") is a local-body match for a seeker who picked a town.
    """
    if item.get("district_id") != criteria.district_id:
        return None
    if not criteria.taluk_id or item.get("taluk_id") != criteria.taluk_id:
        return "district"
    if not criteria.local_body_id or item.get("local_body_id") != criteria.local_body_id:
        return "taluk"
    town = item.get("town_id")
    if criteria.town_id and town not in (None, locs.NO_TOWN) and town == criteria.town_id:
        return "town"
    return "local_body"


def shuffle_key(seed: str, donor_id: str) -> str:
    """Stable pseudo-random order key for one search (OD-22).

    The HMAC key is derived from the seed with SHA-256 so it always has the
    length ``hmac_sha256_hex`` requires.
    """
    key = hashlib.sha256(f"kbdc-search-shuffle:{seed}".encode("utf-8")).hexdigest()
    return hmac_sha256_hex(key, donor_id)


def best_matches(
    area_items: Iterable[Mapping[str, Any]] = (),
    criteria: Optional[AreaCriteria] = None,
    radius_hits: Iterable[tuple] = (),
) -> Dict[str, Candidate]:
    """One candidate per donor: the best tier, then the shortest distance.

    ``area_items`` are willingness-location items from the area index;
    ``radius_hits`` are ``(item, distance_km)`` pairs already within the radius.
    """
    best: Dict[str, Candidate] = {}

    def offer(candidate: Candidate) -> None:
        current = best.get(candidate.donor_id)
        if current is None:
            best[candidate.donor_id] = candidate
            return
        new_key = (TIER_RANK[candidate.tier], candidate.distance_km or 0.0)
        old_key = (TIER_RANK[current.tier], current.distance_km or 0.0)
        if new_key < old_key:
            best[candidate.donor_id] = candidate

    for item, distance in radius_hits:
        offer(Candidate(item["donor_id"], "radius", item.get("area_label") or "", float(distance)))
    if criteria is not None:
        for item in area_items:
            tier = area_tier(item, criteria)
            if tier:
                offer(Candidate(item["donor_id"], tier, item.get("area_label") or ""))
    return best


def searchable_only(candidates: Mapping[str, Candidate], profiles: Mapping[str, Mapping[str, Any]],
                    today: Optional[date] = None) -> Dict[str, Candidate]:
    """Keep candidates whose profile exists and passes ``is_searchable`` (Req 8.4, 13.4)."""
    return {
        donor_id: c
        for donor_id, c in candidates.items()
        if donor_id in profiles and donor_service.is_searchable(profiles[donor_id], today)
    }


def rank(candidates: Iterable[Candidate], seed: str) -> List[Candidate]:
    """Radius matches by distance first, then area tiers, shuffled by ``seed`` within a tier."""
    def key(c: Candidate) -> tuple:
        if c.tier == "radius":
            return (0, c.distance_km, "", c.donor_id)
        return (TIER_RANK[c.tier], 0.0, shuffle_key(seed, c.donor_id), c.donor_id)

    return sorted(candidates, key=key)


def shape(candidate: Candidate, profile: Mapping[str, Any], phone: str) -> dict:
    """The only data a seeker receives for one donor (Req 8.7, 8.8)."""
    radius = candidate.tier == "radius"
    return {
        "name": profile["full_name"],
        "phone": phone,
        "area": candidate.area_label,
        "match": "radius" if radius else "area",
        "distance": distance_band(candidate.distance_km) if radius else None,
    }


def shape_results(ranked: Sequence[Candidate], profiles: Mapping[str, Mapping[str, Any]],
                  phones: Mapping[str, str]) -> List[dict]:
    """Shape ranked candidates. Donors without a known phone number are skipped (nothing to show)."""
    return [shape(c, profiles[c.donor_id], phones[c.donor_id]) for c in ranked if phones.get(c.donor_id)]


# =============================================================================
# Area search (task 8.2; design 6.2, AP-07; Req 8.2, 8.3, 8.5, 8.11, 8.12)
# =============================================================================
#
# One query per search: the ``by-area`` partition ``<blood_group>#<district>``
# (exact blood group only, OD-07), read page by page up to
# ``CANDIDATE_CAP`` items. The whole district is read, not only the most
# specific prefix, so broader matches can follow the specific ones (Req 8.6,
# BR-005). The index projects keys, ``area_label``, ``lat`` and ``lng`` only,
# so the area IDs are taken from ``bg_district`` and ``area_sort``.
#
# Paging (Change 001, design 14.5): no server-side state. ``next_page_token``
# is signed with ``kbdc/<env>/page-token-key`` (``audit_service.sign_page_token``)
# and holds the shuffle seed, the next offset and the search ID, bound to the
# search criteria and valid for one hour. A later page rebuilds the ranked
# list with the same seed and continues from the offset. Profiles are read
# with consistent reads page by page, so consent, availability, status and
# cooldown changes apply immediately (Req 8.12).

import re  # noqa: E402
import secrets  # noqa: E402

from repositories import donors_repository as donors  # noqa: E402
from repositories import reference_repository as ref  # noqa: E402
from services import reference_service  # noqa: E402
from utils import validation as v  # noqa: E402
from utils.crypto import new_uuid  # noqa: E402
from utils.errors import ValidationError  # noqa: E402

PAGE_SIZE = 10
CANDIDATE_CAP = 2000
QUERY_PAGE = 500
PROFILE_CHUNK = 25
NOTICE_TRUNCATED = "RESULTS_TRUNCATED"
PUBLIC_TOKEN_SUBJECT = "public"
_SEED_RE = re.compile(r"^[0-9a-f]{32}$")

AREA_SCHEMA = {
    "blood_group": v.Field(v.string(1, 64)),
    "district_id": v.Field(v.ref_id()),
    "taluk_id": v.Field(v.ref_id(), required=False, nullable=True),
    "local_body_id": v.Field(v.ref_id(), required=False, nullable=True),
    "town_id": v.Field(v.ref_id(), required=False, nullable=True),
    "page_token": v.Field(v.string(1, 1024), required=False, nullable=True),
    # Task 8.3. Closed object: raw coordinates are rejected as unknown fields.
    "radius": v.Field(v.obj({
        "km": v.Field(v.number(0, 1000)),
        "origin_town_id": v.Field(v.ref_id()),
    }), required=False, nullable=True),
}


def _usable(item: Optional[Mapping[str, Any]]) -> bool:
    return bool(item) and item.get("active", True)


def validate_area_criteria(data: Mapping[str, Any]) -> AreaCriteria:
    """District required; taluk, local body and town optional but consistent with each other."""
    district_id, taluk_id = data["district_id"], data.get("taluk_id")
    local_body_id, town_id = data.get("local_body_id"), data.get("town_id")
    errors: Dict[str, str] = {}

    def lookup(kind: str, item_id: str, parent: Optional[str] = None) -> Optional[dict]:
        try:
            return ref.get_item(kind, item_id, parent=parent) if parent else ref.get_item(kind, item_id)
        except ValueError:
            return None

    if not _usable(lookup("district", district_id)):
        raise ValidationError(fields={"district_id": reference_service.NOT_FOUND})
    if taluk_id and not _usable(lookup("taluk", taluk_id, district_id)):
        errors["taluk_id"] = reference_service.NOT_IN_PARENT.format(parent="district")
    if local_body_id:
        if not taluk_id:
            errors["taluk_id"] = "Choose a taluk before choosing a local body."
        else:
            lb = lookup("local_body", local_body_id, district_id)
            if not _usable(lb) or taluk_id not in (lb.get("taluk_ids") or []):
                errors["local_body_id"] = reference_service.NOT_IN_PARENT.format(parent="taluk")
    if town_id:
        if not local_body_id:
            errors["local_body_id"] = "Choose a local body before choosing a town."
        elif "local_body_id" not in errors and not _usable(lookup("town", town_id, local_body_id)):
            errors["town_id"] = reference_service.NOT_IN_PARENT.format(parent="local body")
    if errors:
        raise ValidationError(fields=errors)
    return AreaCriteria(district_id, taluk_id or None, local_body_id or None, town_id or None)


def location_from_index(item: Mapping[str, Any]) -> dict:
    """Area IDs of an index item, from its keys (works with the projected GSI attributes)."""
    district_id = str(item["bg_district"]).split("#", 1)[1]
    taluk_id, local_body_id, town_id, donor_id = str(item["area_sort"]).split("#", 3)
    if local_body_id == locs.NO_LOCAL_BODY:  # the donor chose no local body (Change 004)
        local_body_id = None
    return {"donor_id": donor_id, "district_id": district_id, "taluk_id": taluk_id,
            "local_body_id": local_body_id, "town_id": town_id, "area_label": item.get("area_label") or "",
            "lat": item.get("lat"), "lng": item.get("lng")}


def area_index_items(blood_group: str, district_id: str, *, cap: int = CANDIDATE_CAP) -> tuple:
    """Read the district partition up to ``cap`` items. Returns ``(items, truncated)``."""
    items: List[dict] = []
    start_key = None
    while True:
        page, start_key = locs.query_area(blood_group, district_id, limit=min(QUERY_PAGE, cap - len(items) + 1),
                                          start_key=start_key)
        items.extend(page)
        if len(items) > cap:
            return items[:cap], True
        if not start_key:
            return items, False
        if len(items) == cap:
            return items, True


def criteria_fingerprint(blood_group: str, criteria: AreaCriteria, extra: str = "") -> str:
    parts = [blood_group, criteria.district_id, criteria.taluk_id or "", criteria.local_body_id or "",
             criteria.town_id or "", extra]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def next_page(ranked: Sequence[Candidate], offset: int, *, page_size: int = PAGE_SIZE,
              today: Optional[date] = None) -> tuple:
    """Walk the ranked list from ``offset``.

    Returns ``(shaped, donor_ids, new_offset)``. Profiles are read with
    consistent reads in small chunks; non-searchable donors are skipped
    silently (Req 8.11: nothing hints at hidden donors).
    """
    shaped: List[dict] = []
    shown: List[str] = []
    position = offset
    while position < len(ranked) and len(shaped) < page_size:
        chunk = list(ranked[position:position + PROFILE_CHUNK])
        profiles = donors.batch_get_donors([c.donor_id for c in chunk], consistent=True)
        for c in chunk:
            profile = profiles.get(c.donor_id)
            if profile and profile.get("mobile") and donor_service.is_searchable(profile, today):
                shaped.append(shape(c, profile, profile["mobile"]))
                shown.append(c.donor_id)
            position += 1
            if len(shaped) == page_size:
                break
    return shaped, shown, position


# =============================================================================
# Radius search with area fallback (task 8.3; design 5.5; Req 9.1-9.7, 9.9)
# =============================================================================
#
# ``radius = {"km": n, "origin_town_id": id}``. ``km`` is 20/30/50/100 or a
# custom value within ``custom_radius_min_km``..``custom_radius_max_km``.
# The origin is the selected town's administrator-verified ``ref_point``;
# the browser never sends coordinates (OD-09). Because towns are stored under
# their local body, the request must also carry the district, taluk and local
# body that contain the origin town.
#
# Falls back to area search (with the origin town as the area) and a notice:
#   ``RADIUS_DISABLED``      setting ``radius_search_enabled`` is off;
#   ``RADIUS_FALLBACK_AREA`` the origin town has no verified reference point.
# Otherwise: query every covering geohash cell in parallel, keep candidates
# within R by haversine, then append area matches for locations without
# verified coordinates (Req 9.5). Area matches never show a distance.

from concurrent.futures import ThreadPoolExecutor  # noqa: E402

from utils import config  # noqa: E402
from utils import geo  # noqa: E402
from utils.logging import bind_request_id, current_request_id, emit_metric, reset_request_id  # noqa: E402

FIXED_RADII_KM = (20, 30, 50, 100)
NOTICE_RADIUS_DISABLED = "RADIUS_DISABLED"
NOTICE_RADIUS_FALLBACK = "RADIUS_FALLBACK_AREA"
GEO_WORKERS = 8
KERALA_BOX = (8.0, 13.0, 74.5, 77.5)  # lat min, lat max, lng min, lng max (design 5.5)


def validate_radius_km(km: Any) -> float:
    """Fixed option or a custom value within the configured bounds (Req 9.2, 9.7)."""
    settings = config.get_settings()
    low, high = settings["custom_radius_min_km"], settings["custom_radius_max_km"]
    value = float(km)
    if value in FIXED_RADII_KM:
        return value
    if not low <= value <= high:
        raise ValidationError(fields={"radius.km": f"Choose 20, 30, 50 or 100 km, or a distance from {low} to {high} km."})
    return value


def _in_kerala(lat: float, lng: float) -> bool:
    return KERALA_BOX[0] <= lat <= KERALA_BOX[1] and KERALA_BOX[2] <= lng <= KERALA_BOX[3]


def verified_origin(criteria: AreaCriteria) -> Optional[tuple]:
    """``(lat, lng)`` of the origin town's verified reference point, or ``None``."""
    try:
        town = ref.get_item("town", criteria.town_id, parent=criteria.local_body_id)
    except ValueError:
        return None
    point = (town or {}).get("ref_point") or {}
    if not point.get("verified"):
        return None
    try:
        lat, lng = float(point["lat"]), float(point["lng"])
    except (KeyError, TypeError, ValueError):
        return None
    return (lat, lng) if _in_kerala(lat, lng) else None


def _query_cells(precision: int, blood_group: str, cells: Sequence[str], cap: int) -> tuple:
    """Query each geohash cell in parallel. Returns ``(items, truncated)``."""
    request_id = current_request_id()

    def one(cell: str) -> List[dict]:
        token = bind_request_id(request_id)  # keep the request ID in worker-thread logs
        try:
            out: List[dict] = []
            start_key = None
            while len(out) <= cap:
                page, start_key = locs.query_geo_cell(precision, blood_group, cell, limit=QUERY_PAGE,
                                                      start_key=start_key)
                out.extend(page)
                if not start_key:
                    break
            return out
        finally:
            reset_request_id(token)

    with ThreadPoolExecutor(max_workers=min(GEO_WORKERS, max(1, len(cells)))) as pool:
        batches = list(pool.map(one, cells))
    items = [i for batch in batches for i in batch]
    return (items[:cap], True) if len(items) > cap else (items, False)


def radius_hits(origin: tuple, radius_km: float, blood_group: str, *, cap: int = CANDIDATE_CAP) -> tuple:
    """``([(item, distance_km)], truncated)`` for verified locations within ``radius_km``."""
    precision = geo.precision_for_radius(radius_km)
    cells = geo.covering_cells(origin[0], origin[1], radius_km, precision)
    items, truncated = _query_cells(precision, blood_group, cells, cap)
    hits = []
    for item in items:
        try:
            distance = geo.haversine_km(origin[0], origin[1], float(item["lat"]), float(item["lng"]))
        except (KeyError, TypeError, ValueError):
            continue
        if distance <= radius_km:
            hits.append((item, distance))
    return hits, truncated


def _candidates(blood_group: str, criteria: AreaCriteria, radius: Optional[Mapping[str, Any]], *,
                emit: bool = True) -> tuple:
    """Build candidates for a search. Returns ``(candidates, notices)``."""
    notices: List[str] = []
    hits: List[tuple] = []
    use_radius = False
    if radius is not None:
        if not config.get_settings()["radius_search_enabled"]:
            notices.append(NOTICE_RADIUS_DISABLED)
            if emit:
                emit_metric("SearchFallbackToArea", dimensions={"Reason": "radius_disabled"})
        else:
            origin = verified_origin(criteria)
            if origin is None:
                notices.append(NOTICE_RADIUS_FALLBACK)
                if emit:
                    emit_metric("SearchFallbackToArea", dimensions={"Reason": "no_verified_origin"})
            else:
                use_radius = True
                hits, truncated = radius_hits(origin, float(radius["km"]), blood_group)
                if truncated:
                    notices.append(NOTICE_TRUNCATED)

    items, truncated = area_index_items(blood_group, criteria.district_id)
    if truncated and NOTICE_TRUNCATED not in notices:
        notices.append(NOTICE_TRUNCATED)
    area_items = [location_from_index(i) for i in items]
    if use_radius:
        # Locations with verified coordinates are matched by distance only;
        # the area list adds the ones without coordinates (Req 9.5).
        area_items = [i for i in area_items if i.get("lat") is None or i.get("lng") is None]
    # Geo-index items carry donor_id, area_label, lat, lng: all a radius candidate needs.
    return best_matches(area_items, criteria, radius_hits=hits), notices


# =============================================================================
# Public search and disclosure audit (Change 001; design 14.5; Req 8 C001, 19.6)
# =============================================================================
#
# Every page that returns contacts is audited as ``CONTACT_DISCLOSED`` before
# anything is returned (fail closed: if the audit write fails, the request
# fails and no contact is disclosed). The actor is ``anonymous``; the target
# is the search (``SEARCH`` / search ID, the same on every page of a search).

from services import audit_service  # noqa: E402


def _audit_criteria(blood_group: str, criteria: AreaCriteria, radius: Optional[Mapping[str, Any]]) -> dict:
    return {"blood_group": blood_group, "district_id": criteria.district_id, "taluk_id": criteria.taluk_id,
            "local_body_id": criteria.local_body_id, "town_id": criteria.town_id,
            "radius_km": radius["km"] if radius else None}


def _read_position(token: str, fingerprint: str, now: int) -> tuple:
    """``(seed, offset, search_id)`` from a valid page token, or ``ValidationError``."""
    position = audit_service.read_page_token(token, fingerprint=fingerprint, user_id=PUBLIC_TOKEN_SUBJECT, now=now)
    seed, offset, search_id = position.get("s"), position.get("o"), position.get("q")
    if (not isinstance(seed, str) or not _SEED_RE.match(seed) or isinstance(offset, bool)
            or not isinstance(offset, int) or offset < 0 or not isinstance(search_id, str) or not search_id):
        raise ValidationError(audit_service.PAGE_TOKEN_MESSAGE,
                              fields={"page_token": audit_service.PAGE_TOKEN_MESSAGE})
    return seed, offset, search_id


def search(body: Any, *, now: int, today: Optional[date] = None, page_size: int = PAGE_SIZE) -> dict:
    """``POST /donors/search``: public area or radius search (Change 001).

    Returns ``{"results", "notices", "next_page_token", "message"?}`` plus
    ``_shown_donor_ids`` (internal, removed by the handler).
    """
    data = v.validate(body, AREA_SCHEMA)
    blood_group = data["blood_group"]
    reference_service.validate_blood_group(blood_group)
    radius = data.get("radius")
    if radius is not None:
        radius = {**radius, "km": validate_radius_km(radius["km"])}
        if data.get("town_id") and data["town_id"] != radius["origin_town_id"]:
            raise ValidationError(fields={"town_id": "The town must be the same as the search origin."})
        if not data.get("local_body_id"):
            raise ValidationError(fields={"local_body_id": "Choose the local body of the search origin."})
        data = {**data, "town_id": radius["origin_town_id"]}
    criteria = validate_area_criteria(data)
    extra = f"r{radius['km']}" if radius is not None else ""
    fingerprint = criteria_fingerprint(blood_group, criteria, extra)

    token = data.get("page_token")
    if token:
        seed, offset, search_id = _read_position(token, fingerprint, now)
    else:
        seed, offset, search_id = secrets.token_hex(16), 0, new_uuid()
    candidates, notices = _candidates(blood_group, criteria, radius, emit=not token)
    ranked = rank(candidates.values(), seed)
    results, shown, new_offset = next_page(ranked, offset, page_size=page_size, today=today)

    if shown:
        # Must succeed before anything is returned (A-16, Req 8.10).
        audit_service.record(
            actor_id="anonymous", actor_role="anonymous", action="CONTACT_DISCLOSED", category="contact",
            target_type="SEARCH", target_id=search_id,
            details={"donor_ids": shown, "count": len(shown), "offset": offset,
                     "search": _audit_criteria(blood_group, criteria, radius)},
        )
        emit_metric("ContactsDisclosed", value=len(shown))

    next_token = None
    if new_offset < len(ranked):
        next_token = audit_service.sign_page_token({"s": seed, "o": new_offset, "q": search_id},
                                                   fingerprint=fingerprint, user_id=PUBLIC_TOKEN_SUBJECT, now=now)
    response = {"results": results, "notices": notices, "next_page_token": next_token, "_shown_donor_ids": shown}
    if not results and offset == 0:
        response["message"] = NO_RESULTS_MESSAGE
    return response


# Name used by task 8.2 (area-only callers).
area_search = search
