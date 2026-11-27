"""Directed, mode-specific route cache for the VOYA planning layer.

This module never substitutes straight-line distance for a missing route.
lookup() and matrix() are offline; fetch() is an explicit network operation.
Create one engine per trip/session when integrating with the UI.
"""
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import math
from threading import RLock
from typing import Callable

from routing import SOURCE, RoutingUnavailable, coordinates, get_route


class TravelMode(str, Enum):
    WALKING = "walking"
    DRIVING = "driving"


class RouteStatus(str, Enum):
    VERIFIED = "verified"
    NO_ROUTE = "no_route"
    UNKNOWN = "unknown"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class RouteLeg:
    origin: tuple[float, float]
    destination: tuple[float, float]
    mode: TravelMode
    status: RouteStatus
    distance_m: float | None = None
    duration_s: float | None = None
    source: str | None = None
    observed_at: datetime | None = None
    valid_until: datetime | None = None

    @property
    def duration_minutes(self) -> int | None:
        return None if self.duration_s is None else math.ceil(self.duration_s / 60)


class RoutingEngine:
    def __init__(self, ttl_seconds=3600, max_entries=512,
                 route_provider: Callable = get_route, clock: Callable | None = None):
        if ttl_seconds <= 0 or max_entries < 1:
            raise ValueError("Cache limits must be positive")
        self._ttl = timedelta(seconds=ttl_seconds)
        self._max_entries = max_entries
        self._provider = route_provider
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._cache = OrderedDict()
        self._lock = RLock()

    @staticmethod
    def _key(origin, destination, mode):
        # Exact coordinates; never reuse reversed legs or other travel modes.
        return coordinates(*origin), coordinates(*destination), TravelMode(mode)

    def lookup(self, origin, destination, mode=TravelMode.WALKING) -> RouteLeg:
        key = self._key(origin, destination, mode)
        with self._lock:
            leg = self._cache.get(key)
            now = self._clock()
            if leg is not None and leg.observed_at <= now < leg.valid_until:
                self._cache.move_to_end(key)
                return leg
            self._cache.pop(key, None)
            return RouteLeg(*key, RouteStatus.UNKNOWN)

    def fetch(self, origin, destination, mode=TravelMode.WALKING) -> RouteLeg:
        """Fetch a single directed leg on cache miss. No automatic retry."""
        key = self._key(origin, destination, mode)
        with self._lock:
            cached = self.lookup(*key)
            if cached.status != RouteStatus.UNKNOWN:
                return cached
            a, b, mode = key
            try:
                result = self._provider([{"lat": a[0], "lon": a[1]},
                                         {"lat": b[0], "lon": b[1]}], mode.value)
                now = self._clock()
                if result is None:
                    leg = RouteLeg(*key, RouteStatus.NO_ROUTE, source=SOURCE,
                                   observed_at=now, valid_until=now+self._ttl)
                else:
                    distance, duration = result["distance_m"], result["duration_s"]
                    if any(isinstance(v, bool) or not isinstance(v, (int, float))
                           or not math.isfinite(v) or v < 0 for v in (distance, duration)):
                        raise ValueError("Invalid route metric")
                    leg = RouteLeg(*key, RouteStatus.VERIFIED, float(distance), float(duration),
                                   SOURCE, now, now+self._ttl)
            except (RoutingUnavailable, ValueError, TypeError, KeyError, AttributeError):
                # A transient provider failure is not evidence of an impossible route.
                # Do not cache it as verified or assign an invented duration.
                return RouteLeg(*key, RouteStatus.UNAVAILABLE, source=SOURCE)
            self._cache[key] = leg
            self._cache.move_to_end(key)
            while len(self._cache) > self._max_entries:
                self._cache.popitem(last=False)
            return leg

    def matrix(self, points, mode=TravelMode.WALKING) -> dict:
        """Offline directed matrix of cached legs. Missing entries stay UNKNOWN.

        Does not prefetch all pairs on a shared public routing service.
        """
        return {i: {j: self.lookup(a, b, mode) for j, b in points.items() if i != j}
                for i, a in points.items()}
