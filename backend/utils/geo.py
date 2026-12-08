"""Geospatial helpers for radius search (design 5.5, 5.6; Req 9.4, 9.6).

DynamoDB cannot query "all points within R km", so radius search works in
two steps:

1. ``covering_cells`` lists the geohash cells that intersect a bounding box
   around the circle. The search queries the geo index once per cell to get
   candidates.
2. ``haversine_km`` computes the exact great-circle distance for each
   candidate; only those within R are kept.

``precision_for_radius`` picks precision 4 (about 39 x 19.5 km cells) for
radii up to 50 km and precision 3 (about 156 x 156 km) above that.

``distance_band`` turns a distance into the text shown to seekers. It rounds
up to the nearest 5 km so a donor's exact location cannot be worked out by
searching from several origins (OD-23).

Limitations: distances are straight-line, not road distance. The bounding box
is computed on a sphere with a safety margin; it is designed for India's
latitudes and is not valid across the poles or the 180th meridian.
"""

from __future__ import annotations

import math
from typing import List, Tuple

EARTH_RADIUS_KM = 6371.0088  # mean Earth radius (IUGG)

_BASE32 = "0123456789bcdefghjkmnpqrstuvwxyz"
_DECODE = {ch: i for i, ch in enumerate(_BASE32)}

# Conservative km-per-degree values for the bounding box. One degree of
# latitude is 110.574 km at the equator and grows towards the poles, so using
# the smallest value guarantees the box is never too small. A 1% margin covers
# rounding.
_KM_PER_DEG_LAT_MIN = 110.574
_KM_PER_DEG_LNG_EQUATOR = 111.320
_BOX_MARGIN = 1.01

MAX_CELLS = 200
SMALL_RADIUS_LIMIT_KM = 50


def _check_coordinates(lat: float, lng: float) -> None:
    for value in (lat, lng):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("Coordinates must be finite numbers.")
    if not -90 <= lat <= 90 or not -180 <= lng <= 180:
        raise ValueError("Coordinates are out of range.")


def geohash_encode(lat: float, lng: float, precision: int) -> str:
    """Standard geohash of ``precision`` characters."""
    _check_coordinates(lat, lng)
    if not 1 <= precision <= 12:
        raise ValueError("Geohash precision must be 1-12.")
    lat_lo, lat_hi = -90.0, 90.0
    lng_lo, lng_hi = -180.0, 180.0
    chars: List[str] = []
    bits = 0
    bit_count = 0
    even = True  # geohash starts with a longitude bit
    while len(chars) < precision:
        if even:
            mid = (lng_lo + lng_hi) / 2
            if lng >= mid:
                bits = (bits << 1) | 1
                lng_lo = mid
            else:
                bits <<= 1
                lng_hi = mid
        else:
            mid = (lat_lo + lat_hi) / 2
            if lat >= mid:
                bits = (bits << 1) | 1
                lat_lo = mid
            else:
                bits <<= 1
                lat_hi = mid
        even = not even
        bit_count += 1
        if bit_count == 5:
            chars.append(_BASE32[bits])
            bits = 0
            bit_count = 0
    return "".join(chars)


def geohash_bounds(geohash: str) -> Tuple[float, float, float, float]:
    """Return ``(lat_min, lat_max, lng_min, lng_max)`` of a geohash cell."""
    if not geohash:
        raise ValueError("Empty geohash.")
    lat_lo, lat_hi = -90.0, 90.0
    lng_lo, lng_hi = -180.0, 180.0
    even = True
    for ch in geohash.lower():
        if ch not in _DECODE:
            raise ValueError("Invalid geohash character.")
        value = _DECODE[ch]
        for shift in range(4, -1, -1):
            bit = (value >> shift) & 1
            if even:
                mid = (lng_lo + lng_hi) / 2
                if bit:
                    lng_lo = mid
                else:
                    lng_hi = mid
            else:
                mid = (lat_lo + lat_hi) / 2
                if bit:
                    lat_lo = mid
                else:
                    lat_hi = mid
            even = not even
    return lat_lo, lat_hi, lng_lo, lng_hi


def cell_size_degrees(precision: int) -> Tuple[float, float]:
    """``(height, width)`` in degrees of a geohash cell at ``precision``."""
    total_bits = 5 * precision
    lng_bits = (total_bits + 1) // 2
    lat_bits = total_bits // 2
    return 180.0 / (2 ** lat_bits), 360.0 / (2 ** lng_bits)


def bounding_box(lat: float, lng: float, radius_km: float) -> Tuple[float, float, float, float]:
    """Box ``(lat_min, lat_max, lng_min, lng_max)`` that contains the whole circle."""
    _check_coordinates(lat, lng)
    if isinstance(radius_km, bool) or not isinstance(radius_km, (int, float)) or not 0 < radius_km <= 1000:
        raise ValueError("Radius must be between 0 and 1000 km.")
    dlat = radius_km / _KM_PER_DEG_LAT_MIN * _BOX_MARGIN
    lat_min = max(-90.0, lat - dlat)
    lat_max = min(90.0, lat + dlat)
    # Longitude degrees shrink with latitude; use the box edge furthest from
    # the equator so the width is never too small.
    widest_lat = min(89.0, max(abs(lat_min), abs(lat_max)))
    dlng = radius_km / (_KM_PER_DEG_LNG_EQUATOR * math.cos(math.radians(widest_lat))) * _BOX_MARGIN
    return lat_min, lat_max, max(-180.0, lng - dlng), min(180.0, lng + dlng)


def precision_for_radius(radius_km: float) -> int:
    """Geohash precision used for a search radius (design 5.5)."""
    return 4 if radius_km <= SMALL_RADIUS_LIMIT_KM else 3


def covering_cells(lat: float, lng: float, radius_km: float, precision: int) -> List[str]:
    """Geohash cells of ``precision`` that intersect the circle's bounding box.

    Every point within ``radius_km`` of the origin lies in one of the returned
    cells. Raises ``ValueError`` if more than ``MAX_CELLS`` would be needed.
    """
    lat_min, lat_max, lng_min, lng_max = bounding_box(lat, lng, radius_km)
    height, width = cell_size_degrees(precision)
    row_start = math.floor((lat_min + 90.0) / height)
    row_end = math.floor((lat_max + 90.0) / height)
    col_start = math.floor((lng_min + 180.0) / width)
    col_end = math.floor((lng_max + 180.0) / width)
    count = (row_end - row_start + 1) * (col_end - col_start + 1)
    if count > MAX_CELLS:
        raise ValueError("Search area is too large for this precision.")
    cells = []
    for row in range(row_start, row_end + 1):
        centre_lat = -90.0 + (row + 0.5) * height
        if not -90.0 < centre_lat < 90.0:
            continue
        for col in range(col_start, col_end + 1):
            centre_lng = -180.0 + (col + 0.5) * width
            if not -180.0 < centre_lng < 180.0:
                continue
            cells.append(geohash_encode(centre_lat, centre_lng, precision))
    return sorted(set(cells))


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometres."""
    _check_coordinates(lat1, lng1)
    _check_coordinates(lat2, lng2)
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def distance_band(distance_km: float) -> str:
    """Seeker-facing distance text, rounded up to the nearest 5 km (OD-23)."""
    if isinstance(distance_km, bool) or not isinstance(distance_km, (int, float)) or not math.isfinite(distance_km) or distance_km < 0:
        raise ValueError("Distance must be a non-negative number.")
    if distance_km < 5:
        return "under 5 km"
    return f"about {int(math.ceil(distance_km / 5.0) * 5)} km"
