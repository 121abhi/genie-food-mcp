"""Distance, travel time and delivery ETA. ETA = prep time + distance-based travel."""

import math

from ..config import get_settings

CITY_CENTROIDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

_CITY_ALIASES = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "pune": "Pune",
    "poona": "Pune",
}


def canonical_city(name: str | None) -> str | None:
    """Map user spellings to the dataset's city names; None when unknown."""
    if not name:
        return None
    return _CITY_ALIASES.get(name.strip().lower())


def city_centroid(name: str | None) -> tuple[float, float] | None:
    c = canonical_city(name)
    return CITY_CENTROIDS[c] if c else None


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def travel_minutes(r_lat: float, r_lng: float, u_lat: float, u_lng: float) -> int:
    s = get_settings()
    km = haversine_km(r_lat, r_lng, u_lat, u_lng)
    return math.ceil(km * s.min_per_km) + s.handoff_min


def eta_minutes(prep_minutes: int, travel: int) -> int:
    return int(prep_minutes) + int(travel)
