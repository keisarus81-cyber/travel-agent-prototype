"""Initial itinerary and geographic helpers, independent of Streamlit/APIs."""
from datetime import date
import hashlib
import math

from trip_models import Activity, Place, Priority, TasteProfile, TripIntent, TripState


def distance_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 6371 * 2 * math.asin(min(1, math.sqrt(h)))


# Draft walking estimate, not a measured street route. The multiplier and
# walking speed are prototype assumptions, not facts about an individual user.
WALKING_SPEED_KMH = 4.0
WALKING_DISTANCE_FACTOR = 1.25


def estimated_walking_minutes(a, b) -> int:
    """Round up an estimated walking time; no network or AI requests."""
    for lat, lon in (a, b):
        if not (math.isfinite(lat) and math.isfinite(lon)
                and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Invalid walking coordinates")
    return math.ceil(distance_km(a, b) * WALKING_DISTANCE_FACTOR * 60 / WALKING_SPEED_KMH)


def minutes(value: str) -> int:
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        raise ValueError("Time must use HH:MM")
    hour, minute = map(int, value.split(":"))
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("Invalid time")
    return hour * 60 + minute


def time_text(value: int) -> str:
    if not 0 <= value < 1440:
        raise ValueError("Time is outside this day")
    return f"{value//60:02d}:{value%60:02d}"


def normalize_places(raw: list[dict]) -> dict[str, Place]:
    result = {}
    for p in raw:
        try:
            lat, lon = float(p["lat"]), float(p["lon"])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180) or not p.get("name"):
                continue
            identity = f"{p['name']}|{lat:.6f}|{lon:.6f}"
            pid = str(p.get("id") or hashlib.sha256(identity.encode()).hexdigest()[:16])
            category = p.get("category", "attraction")
            environment = "indoor" if category in ("museum", "gallery") else "outdoor" if category == "park" else "unknown"
            result[pid] = Place(pid, p["name"], category, lat, lon, environment,
                                "category heuristic (unverified)")
        except (KeyError, TypeError, ValueError):
            continue
    return result


def create_initial_trip(intent: TripIntent, taste: TasteProfile, places: dict[str, Place],
                        center: tuple[float, float]) -> TripState:
    from copy import deepcopy
    intent = deepcopy(intent)
    if not 1 <= intent.number_of_days <= 14:
        raise ValueError("Trip must have 1–14 days")
    interests = intent.interests or taste.preferred_categories
    must = set(intent.must_do_place_ids)
    if must & set(intent.avoid_place_ids) or not must <= places.keys():
        raise ValueError("Must-do places must be known and not also avoided")
    pool = [p for p in places.values() if p.id not in intent.avoid_place_ids]
    slots = {"relaxed": ["10:00", "14:00", "18:00"],
             "balanced": ["09:30", "12:00", "15:30", "19:00"],
             "busy": ["09:00", "11:00", "13:30", "16:00", "19:00"]}[intent.pace]
    if len(must) > len(slots)*intent.number_of_days:
        raise ValueError("Too many must-do places for this pace and trip length")
    activities = []
    for day in range(1, intent.number_of_days + 1):
        previous = center
        previous_activity = None
        for slot in slots:
            if not pool:
                break
            reachable = pool
            if previous_activity is not None:
                available = minutes(slot) - minutes(previous_activity.start_time) - previous_activity.duration
                reachable = [p for p in pool if estimated_walking_minutes(previous, (p.lat, p.lon)) <= available]
            if not reachable:
                # Leave this slot free rather than silently schedule an impossible transfer.
                continue
            selected = min(reachable, key=lambda p: (p.id not in must,
                           bool(interests) and p.category not in interests,
                           distance_km(previous, (p.lat, p.lon)), p.id))
            pool.remove(selected)
            important = selected.id in must
            activities.append(Activity(
                id=f"a{len(activities)+1}", place_id=selected.id, name=selected.name,
                category=selected.category, lat=selected.lat, lon=selected.lon,
                day=day, start_time=slot, importance_score=10 if important else 4,
                priority=Priority.MUST_DO if important else Priority.FLEXIBLE,
                removable=not important,
                reason="User must-do" if important else "Preferences and geographic proximity"))
            previous = (selected.lat, selected.lon)
            previous_activity = activities[-1]
    if not activities:
        raise ValueError("No usable places remain")
    if not must <= {a.place_id for a in activities}:
        raise ValueError("Local planner could not fit all must-do places into reachable slots. "
                         "Try more days or a different pace.")
    return TripState(intent, activities, current_location=center)


def demo_trip():
    """Entirely synthetic venue records; never presented as live API results."""
    places = {p.id: p for p in [
        Place("demo-park", "Demo riverside garden", "park", 41.90, 12.48, "outdoor", "demo fixture", "Demo fixture"),
        Place("demo-museum", "Demo history museum", "museum", 41.902, 12.481, "indoor", "demo fixture", "Demo fixture"),
        Place("demo-gallery", "Demo art gallery", "gallery", 41.903, 12.483, "indoor", "demo fixture", "Demo fixture"),
        Place("demo-landmark", "Demo booked landmark", "attraction", 41.891, 12.492, "outdoor", "demo fixture", "Demo fixture"),
    ]}
    intent = TripIntent("Demo city", date.today(), number_of_days=2)
    activities = [Activity("a1", "demo-park", "Demo riverside garden", "park", 41.90, 12.48,
                           1, "10:00", importance_score=2, priority=Priority.OPTIONAL),
                  Activity("a2", "demo-landmark", "Demo booked landmark", "attraction", 41.891, 12.492,
                           1, "14:00", importance_score=10, priority=Priority.MUST_DO,
                           booked=True, paid=True, removable=False, reason="Main reason for this trip"),
                  Activity("a3", "demo-gallery", "Demo art gallery", "gallery", 41.903, 12.483,
                           2, "11:00", importance_score=4)]
    return TripState(intent, activities, current_location=(41.90, 12.48)), places


def apply_initial_assignments(trip, places, assignments):
    """An LLM can assign supplied places, never create facts or alter slot constraints."""
    from copy import deepcopy
    from constraints import schedule_errors
    from trip_models import ActivityStatus
    if trip.revision or trip.reservations or any(a.locked or a.booked or a.paid or a.fixed_time
            or a.state != ActivityStatus.PLANNED for a in trip.itinerary):
        raise ValueError("Initial assignments cannot overwrite an active/protected trip")
    if not isinstance(assignments, list) or len(assignments) != len(trip.itinerary):
        raise ValueError("AI plan must preserve every slot")
    mapping = {}
    for item in assignments:
        if (not isinstance(item, dict) or set(item) != {"activity_id", "place_id"}
                or not isinstance(item["activity_id"], str) or not isinstance(item["place_id"], str)
                or item["activity_id"] in mapping or item["place_id"] not in places):
            raise ValueError("Unknown/duplicate activity or invented place")
        mapping[item["activity_id"]] = item["place_id"]
    chosen = set(mapping.values())
    if (set(mapping) != {a.id for a in trip.itinerary} or len(chosen) != len(mapping)
            or not set(trip.intent.must_do_place_ids) <= chosen
            or chosen & set(trip.intent.avoid_place_ids)):
        raise ValueError("Assignments violate trip intent or uniqueness")
    result = deepcopy(trip)
    for a in result.itinerary:
        p = places[mapping[a.id]]
        a.place_id, a.name, a.category, a.lat, a.lon = p.id, p.name, p.category, p.lat, p.lon
        important = p.id in trip.intent.must_do_place_ids
        a.priority = Priority.MUST_DO if important else Priority.FLEXIBLE
        a.importance_score, a.removable = (10, False) if important else (4, True)
        a.reason = "User must-do" if important else "AI-proposed selection from supplied places"
    if schedule_errors(result):
        raise ValueError("Invalid initial schedule")
    return result
