"""Convert fresh observations into issues, without deciding to change the trip."""
from datetime import timedelta
from uuid import uuid4

from trip_models import ActivityStatus, Event, LiveFact, TripState, utcnow


def weather_facts(forecast: list[dict], observed_at=None) -> list[LiveFact]:
    now = observed_at or utcnow()
    return [LiveFact(f"weather:{row['date']}:{now.isoformat()}", "weather", dict(row),
                     "Open-Meteo", 0.8, now, now + timedelta(minutes=30))
            for row in forecast if row.get("date")]


def detect_events(trip: TripState, places, facts: list[LiveFact], now=None) -> list[Event]:
    now = now or utcnow()
    events = []
    for fact in facts:
        if not fact.is_fresh(now):
            continue
        for activity in trip.remaining_activities:
            if activity.day < trip.current_day:
                continue
            if fact.activity_id and fact.activity_id != activity.id:
                continue
            value = fact.value
            kind, severity, description = None, 0.0, ""
            if fact.fact_type == "weather":
                day_date = (trip.intent.start_date + timedelta(days=activity.day-1)).isoformat()
                place = places.get(activity.place_id)
                rain = value.get("rain_probability")
                if (value.get("date") == day_date and place and place.environment == "outdoor"
                        and isinstance(rain, (int, float)) and 0 <= rain <= 100 and rain >= 20):
                    kind, severity = "rain", rain / 100
                    description = f"{rain}% rain probability affects {activity.name}. Exposure: {place.environment_source}."
            elif fact.fact_type == "closure" and fact.activity_id and value.get("closed") is True:
                if value.get("place_id", activity.place_id) == activity.place_id:
                    kind, severity, description = "closure", 1.0, f"Closure reported for {activity.name}."
            elif fact.fact_type in {"delay", "travel_time"} and fact.activity_id:
                delay = value.get("delay_minutes")
                if isinstance(delay, (int, float)) and 0 < delay <= 720:
                    kind, severity = "delay", min(1, delay / 60)
                    description = f"{activity.name}: {delay} minutes of delay."
            elif fact.fact_type == "free_time" and fact.activity_id:
                free = value.get("minutes")
                if isinstance(free, (int, float)) and 0 < free <= 720:
                    kind, severity = "free_time", min(0.4, free / 120)
                    description = f"{free} free minutes before {activity.name}; keeping a break is valid."
            if kind:
                events.append(Event(f"{fact.id}:{activity.id}", kind, activity.id, severity,
                                    description, [fact.id], fact.simulated))
    return events


def simulate_fact(trip: TripState, activity_id: str, kind: str, now=None) -> LiveFact:
    now = now or utcnow()
    activity = next(a for a in trip.itinerary if a.id == activity_id)
    values = {
        "heavy_rain": ("weather", {"date": (trip.intent.start_date + timedelta(days=activity.day-1)).isoformat(),
                                   "rain_probability": 95, "precipitation": 18}),
        "small_weather_change": ("weather", {"date": (trip.intent.start_date + timedelta(days=activity.day-1)).isoformat(),
                                             "rain_probability": 20}),
        "closure": ("closure", {"closed": True, "place_id": activity.place_id}),
        "delay": ("delay", {"delay_minutes": 45}),
        "small_delay": ("delay", {"delay_minutes": 20}),
        "free_time": ("free_time", {"minutes": 45}),
    }
    fact_type, value = values[kind]
    return LiveFact(f"simulation:{uuid4().hex}", fact_type, value, "Developer simulation",
                    1.0, now, now+timedelta(minutes=30), activity_id, simulated=True)
