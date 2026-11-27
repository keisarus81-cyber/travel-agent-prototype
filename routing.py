"""OSRM street-network adapter for walking and driving.

FOSSGIS public service: prototype use only, not a production SLA.
No straight-line fallback. Driving durations do not include live traffic.
"""
import math
import threading
import time

import requests

ROUTING_BASE = "https://routing.openstreetmap.de"
ROUTING_URL = f"{ROUTING_BASE}/routed-foot/route/v1/driving"
DRIVING_ROUTING_URL = f"{ROUTING_BASE}/routed-car/route/v1/driving"
HEADERS = {"User-Agent": "VOYA-TravelPrototype/0.2"}
_REQUEST_LOCK = threading.Lock()
SOURCE = "FOSSGIS OSRM / OpenStreetMap"


class RoutingUnavailable(RuntimeError):
    """The provider failed or returned data we cannot trust."""


def coordinates(lat, lon):
    """Validate coordinates and return a (latitude, longitude) tuple."""
    if isinstance(lat, bool) or isinstance(lon, bool):
        raise ValueError("Invalid coordinates")
    lat, lon = float(lat), float(lon)
    if not (math.isfinite(lat) and math.isfinite(lon)
            and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid coordinates")
    return lat, lon


def _metric(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Invalid route metric")
    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid route metric")
    return float(value)


def get_route(activities, mode="walking"):
    """Get actual network geometry, distance (m), and duration (s).

    None means the provider explicitly found no route (or fewer than two points).
    RoutingUnavailable means the provider result is unknown/unusable.
    The FOSSGIS profile is selected by the URL prefix, not the /driving suffix.
    """
    urls = {"walking": ROUTING_URL, "driving": DRIVING_ROUTING_URL}
    if mode not in urls:
        raise ValueError(f"Unsupported travel mode: {mode}")
    if len(activities) < 2:
        return None
    points = [coordinates(a["lat"], a["lon"]) for a in activities]
    # OSRM expects longitude,latitude.
    encoded = ";".join(f"{lon},{lat}" for lat, lon in points)
    params = {"overview": "full", "geometries": "geojson", "steps": "false"}
    try:
        # Shared by walking/driving calls in this process. No background prefetch.
        with _REQUEST_LOCK:
            time.sleep(1.1)
            response = requests.get(f"{urls[mode]}/{encoded}", params=params,
                                    headers=HEADERS, timeout=40)
        # OSRM may use a non-2xx status for an explicit NoRoute result.
        data = response.json()
        if data.get("code") in {"NoRoute", "NoSegment"}:
            return None
        response.raise_for_status()
        if data.get("code") != "Ok":
            raise RoutingUnavailable("Routing service did not return a usable route")
        route = data["routes"][0]
        legs = [{"distance_m": _metric(leg["distance"]),
                 "duration_s": _metric(leg["duration"])} for leg in route["legs"]]
        if len(legs) != len(points) - 1:
            raise ValueError("Unexpected number of route legs")
        geometry = [list(coordinates(p[1], p[0]))
                    for p in route["geometry"]["coordinates"]]
        if len(geometry) < 2:
            raise ValueError("Missing route geometry")
        return {"route_points": geometry, "distance_m": _metric(route["distance"]),
                "duration_s": _metric(route["duration"]), "legs": legs}
    except (requests.RequestException, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        raise RoutingUnavailable("Unable to retrieve valid street-network routing data") from exc


def get_walking_route(activities):
    """Backward-compatible entry point used by the current map."""
    return get_route(activities, "walking")


def get_driving_route(activities):
    return get_route(activities, "driving")


def format_distance(distance_m):
    if distance_m < 1000:
        return f"{round(distance_m)} מטר"
    return f"{distance_m / 1000:.1f} ק״מ"


def format_duration(duration_s):
    minutes = round(duration_s / 60)
    if minutes < 60:
        return f"{minutes} דקות"
    hours, remaining_minutes = divmod(minutes, 60)
    if remaining_minutes == 0:
        return f"{hours} שעות"
    return f"{hours} שעות ו-{remaining_minutes} דקות"
