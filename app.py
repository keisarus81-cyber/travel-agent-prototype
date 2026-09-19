"""VOYA Streamlit prototype. TripState is the sole itinerary source of truth."""
from datetime import date, datetime, timedelta
from copy import deepcopy
import json
from html import escape

import folium
import streamlit as st
from streamlit_folium import st_folium

from ai_planner import build_trip_context, plan_trip_with_ai
from event_detector import detect_events, simulate_fact, weather_facts
from learning import Feedback, record_feedback
from places import get_city_coordinates, get_places_near_city
from planning import apply_initial_assignments, create_initial_trip, demo_trip, normalize_places
from routing import get_walking_route, format_distance, format_duration
from trip_manager import apply_evaluation, evaluate, explain, undo
from trip_models import (ActivityStatus, Autonomy, DecisionContext, Priority, TasteProfile,
                         TripIntent, to_data, utcnow)
from weather import get_weather_forecast


@st.cache_data(ttl=1800, show_spinner=False)
def load_weather(lat, lon, days):
    # Timestamp at retrieval, not on every rerender of cached data.
    return weather_facts(get_weather_forecast(lat, lon, days=days))


@st.cache_data(ttl=3600, show_spinner=False)
def load_route(coordinates):
    return get_walking_route([{"lat": lat, "lon": lon} for lat, lon in coordinates])


def install_trip(trip, places, location, facts, demo=False, message="Local planner"):
    st.session_state.trip_instance = st.session_state.get("trip_instance", 0)+1
    st.session_state.update(trip=trip, places=places, location=location, facts=facts,
                            demo=demo, planning_message=message)
    for key in ("evaluation", "undo_record"):
        st.session_state.pop(key, None)


def apply_selected(evaluation, approved=False):
    try:
        trip, record = apply_evaluation(st.session_state.trip, evaluation, approved)
        st.session_state.trip = trip
        st.session_state.undo_record = record
        if approved:
            record_feedback(st.session_state.taste, Feedback(record.candidate_id, "accepted",
                context={"event": evaluation.context.event.event_type, "simulated": evaluation.context.event.simulated}))
    except ValueError as error:
        st.error(str(error))
        return False
    return True


def run_event(event, facts, use_ai):
    context = DecisionContext(st.session_state.trip, st.session_state.taste,
                              st.session_state.places, facts, event)
    with st.spinner("Comparing local changes…"):
        evaluation = evaluate(context, use_ai)
    st.session_state.evaluation = evaluation
    if evaluation.autonomy.decision == Autonomy.AUTO:
        apply_selected(evaluation)


def show_evaluation():
    evaluation = st.session_state.get("evaluation")
    if not evaluation:
        return
    st.subheader("EVENT DETECTED")
    st.write(evaluation.context.event.description)
    if evaluation.context.event.simulated:
        st.warning("SIMULATED observation — not a live-world report. Changes affect only this session itinerary.")
    st.caption(evaluation.generation_message)
    st.subheader("OPTIONS CONSIDERED")
    rows = [{"Option": o.candidate.candidate_id, "Action": o.candidate.action_type.value,
             "Valid": o.valid, "Score": o.score if o.valid else None,
             "Disruption": o.breakdown.get("disruption_penalty"),
             "Details": "; ".join(o.reasons)} for o in evaluation.decision.options]
    st.dataframe(rows, hide_index=True, width="stretch")
    with st.expander("Full scoring and proposed patches"):
        st.json(to_data(evaluation.decision))
    st.subheader("SELECTED CHANGE")
    selected = evaluation.decision.selected
    st.write(selected.candidate.action_type.value if selected else "No feasible safe change")
    if selected:
        for change in selected.candidate.proposed_changes:
            before = next(a for a in evaluation.context.trip.itinerary if a.id == change.activity_id)
            name = st.session_state.places[change.replacement_place_id].name if change.replacement_place_id else before.name
            st.write(f"{before.name} · day {before.day}, {before.start_time} → "
                     f"{name} · day {change.day or before.day}, {change.start_time or before.start_time}")
    st.subheader("WHY")
    explanation = explain(evaluation)
    st.write(" ".join(evaluation.decision.reasons))
    if selected:
        st.write("Unchanged activities: " + (", ".join(explanation["unchanged_activity_ids"]) or "none"))
        st.caption(f"Observation confidence: {explanation['confidence']:.0%}. "
                   "This is not a guarantee of venue availability or model accuracy.")
        if explanation["assumptions"]:
            st.write("Assumptions: " + " ".join(explanation["assumptions"]))
    with st.expander("Facts, provenance and explanation"):
        st.json(to_data(explanation))
    st.subheader(f"AUTONOMY DECISION: {evaluation.autonomy.decision.value}")
    st.write(evaluation.autonomy.reason)
    stale = st.session_state.trip != evaluation.context.trip and not evaluation.applied
    if stale:
        st.warning("Trip changed. Evaluate the event again before applying this proposal.")
    if evaluation.applied:
        st.success("Applied to TripState. Itinerary and map use this same state. Undo is available until another edit.")
    elif evaluation.dismissed:
        st.info("Proposal rejected; the itinerary is unchanged.")
    elif evaluation.autonomy.decision == Autonomy.ASK and not stale:
        yes, no = st.columns(2)
        if yes.button("Approve selected change", type="primary"):
            if apply_selected(evaluation, approved=True):
                st.rerun()
        if no.button("Reject selected change"):
            evaluation.dismissed = True
            record_feedback(st.session_state.taste, Feedback(selected.candidate.candidate_id, "rejected",
                context={"event": evaluation.context.event.event_type, "simulated": evaluation.context.event.simulated}))
            st.rerun()
    with st.form("decision_feedback"):
        rating = st.slider("Decision rating", 1, 5, 3)
        comment = st.text_input("Feedback comment")
        if st.form_submit_button("Save feedback"):
            record_feedback(st.session_state.taste, Feedback(selected.candidate.candidate_id if selected else "blocked",
                "rating", comment, rating, {"simulated": evaluation.context.event.simulated}))
            st.success("Evidence saved for this session. Long-term preferences have not been inferred or rewritten.")


def main():
    st.set_page_config(page_title="VOYA · Adaptive Trip Manager", page_icon="🧭", layout="wide")
    st.title("VOYA")
    st.caption("Adaptive + Autonomous Trip Manager · Small changes. Protected priorities.")
    if "taste" not in st.session_state:
        st.session_state.taste = TasteProfile()
    categories = ["museum", "gallery", "park", "attraction"]
    with st.sidebar:
        st.header("Long-term taste")
        st.caption("Session profile. Current trip preferences take precedence.")
        taste = st.session_state.taste
        with st.form("taste_form"):
            preferred = st.multiselect("Usual interests", categories, default=taste.preferred_categories)
            typical_budget = st.selectbox("Usual budget", ["low", "medium", "high"], index=["low", "medium", "high"].index(taste.typical_budget))
            typical_pace = st.selectbox("Usual pace", ["relaxed", "balanced", "busy"], index=["relaxed", "balanced", "busy"].index(taste.preferred_pace))
            tolerance = st.number_input("Usual walking tolerance (km/day)", 0.0, 30.0, taste.walking_tolerance_km)
            food = st.text_input("Food preferences", value=", ".join(taste.food_preferences))
            local = st.selectbox("Local vs touristy", ["unspecified", "local", "touristy"], index=["unspecified", "local", "touristy"].index(taste.local_preference))
            crowds = st.selectbox("Crowd preference", ["unspecified", "quiet", "lively"], index=["unspecified", "quiet", "lively"].index(taste.crowd_preference))
            if st.form_submit_button("Save taste"):
                taste.preferred_categories, taste.typical_budget, taste.preferred_pace = preferred, typical_budget, typical_pace
                taste.walking_tolerance_km, taste.food_preferences = tolerance, [x.strip() for x in food.split(",") if x.strip()]
                taste.local_preference, taste.crowd_preference = local, crowds
                st.session_state.pop("evaluation", None)
                st.success("Taste saved.")
        st.caption(f"{len(taste.evidence)} feedback records. Preferences change only through your edits.")
        use_ai = st.checkbox("Use OpenAI for planning and options", value=False)
        st.caption("Sends supplied trip context on explicit build/evaluate actions. Falls back locally if unavailable.")
        if st.button("Load offline demo"):
            trip, demo_places = demo_trip()
            install_trip(trip, demo_places, {"lat": 41.90, "lon": 12.48}, [], True, "Synthetic demo; no APIs called.")
            st.rerun()

    with st.expander("Plan a trip", expanded="trip" not in st.session_state):
        with st.form("setup"):
            destination = st.text_input("Destination", placeholder="Rome")
            start = st.date_input("Start date", min_value=date.today(), value=date.today())
            days = st.number_input("Number of days", 1, 14, 3)
            travelers = st.number_input("Travelers", 1, 20, 2)
            budget = st.selectbox("Trip budget", ["low", "medium", "high"], index=["low", "medium", "high"].index(taste.typical_budget))
            pace = st.selectbox("Trip pace", ["relaxed", "balanced", "busy"], index=["relaxed", "balanced", "busy"].index(taste.preferred_pace))
            interests = st.multiselect("Trip interests (empty uses taste)", categories)
            notes = st.text_area("Trip notes")
            low_walking = st.checkbox("Minimize walking")
            strict_budget = st.checkbox("Strict budget")
            family = st.checkbox("Family trip")
            romantic = st.checkbox("Romantic trip")
            food_priority = st.checkbox("Food priority")
            if st.form_submit_button("Find real places", type="primary"):
                try:
                    if not destination.strip():
                        raise ValueError("Enter a destination")
                    with st.spinner("Finding the destination and real places…"):
                        location = get_city_coordinates(destination.strip())
                        if not location:
                            raise ValueError("Destination not found")
                        real_places = normalize_places(get_places_near_city(location["lat"], location["lon"]))
                        if not real_places:
                            raise ValueError("No usable places returned")
                    intent = TripIntent(destination.strip(), start, days, travelers, budget, pace, interests, notes,
                                        low_walking, romantic, family, food_priority, strict_budget)
                    st.session_state.discovery = (intent, real_places, location)
                except ValueError as error:
                    st.error(str(error))
                except Exception:
                    st.error("Place service unavailable. Retry later or load the offline demo.")
        if "discovery" in st.session_state:
            saved_intent, found, location = st.session_state.discovery
            intent = deepcopy(saved_intent)
            st.write(f"{len(found)} places near {location['name']}. Choose must-dos before building.")
            with st.form("build"):
                must = st.multiselect("Must-do places", list(found), format_func=lambda pid: found[pid].name)
                avoid = st.multiselect("Places to avoid", list(found), format_func=lambda pid: found[pid].name)
                if st.form_submit_button("Build itinerary"):
                    try:
                        intent.must_do_place_ids, intent.avoid_place_ids = must, avoid
                        trip = create_initial_trip(intent, taste, found, (location["lat"], location["lon"]))
                        horizon = min(16, max(1, (intent.start_date-date.today()).days+intent.number_of_days))
                        try:
                            facts = load_weather(location["lat"], location["lon"], horizon)
                        except Exception:
                            facts = []
                        message = "Local planning: interests and proximity, with fixed draft slots."
                        if use_ai:
                            context = build_trip_context(intent.destination, intent.number_of_days, intent.travelers,
                                intent.budget, intent.pace, intent.interests, intent.notes, found, facts,
                                intent=intent, taste=taste, slots=trip.itinerary)
                            with st.spinner("Requesting initial place assignments…"):
                                result = plan_trip_with_ai(context)
                            message = result["message"]
                            if result["plan"] is not None:
                                try:
                                    trip = apply_initial_assignments(trip, found, result["plan"])
                                    message = "AI place assignments validated and stored in TripState."
                                except ValueError:
                                    message = "AI assignments failed validation; the local itinerary was retained."
                        install_trip(trip, found, location, facts, False, message)
                        st.rerun()
                    except ValueError as error:
                        st.error(str(error))

    if "trip" not in st.session_state:
        st.info("Find real places to start, or load the offline demo to exercise the decision engine.")
        return
    trip, places = st.session_state.trip, st.session_state.places
    st.header(f"Your trip · {trip.intent.destination}")
    st.caption(st.session_state.planning_message)
    if st.session_state.demo:
        st.warning("DEMO: all venue records and reservation flags are synthetic examples.")
    st.info("Draft times and durations are planning choices. Opening hours, prices and availability are unknown. "
            "Indoor/outdoor labels from real POIs are category heuristics. No bookings or payments are performed.")

    with st.expander("Current trip state"):
        with st.form("live_state"):
            current_day = st.number_input("Current day", 1, trip.intent.number_of_days, trip.current_day)
            current_time = st.time_input("Local trip time", value=datetime.strptime(trip.current_time, "%H:%M").time())
            free_time = st.number_input("Free time (minutes)", 0, 720, trip.free_time_minutes)
            budget_known = st.checkbox("Remaining budget is known", value=trip.remaining_budget is not None)
            remaining_budget = st.number_input("Remaining budget (trip currency)", 0.0, value=float(trip.remaining_budget or 0))
            latitude = st.number_input("Current latitude", -90.0, 90.0, float((trip.current_location or (0, 0))[0]), format="%.6f")
            longitude = st.number_input("Current longitude", -180.0, 180.0, float((trip.current_location or (0, 0))[1]), format="%.6f")
            if st.form_submit_button("Update trip state"):
                trip.current_day, trip.current_time = current_day, current_time.strftime("%H:%M")
                trip.free_time_minutes, trip.remaining_budget = free_time, remaining_budget if budget_known else None
                trip.current_location = (latitude, longitude)
                trip.revision += 1
                st.rerun()
        st.caption(f"Completed: {len(trip.completed_activities)} · Skipped: {len(trip.skipped_activities)} · Remaining: {len(trip.remaining_activities)}")
        st.download_button("Export trip state", data=json.dumps(to_data(trip), indent=2), file_name="voya_trip.json")

    with st.expander("Developer panel · Simulate an event", expanded=True):
        planned = trip.remaining_activities
        if planned:
            activity_id = st.selectbox("Affected activity", [a.id for a in planned],
                format_func=lambda aid: next(f"{a.name} (day {a.day})" for a in planned if a.id == aid))
            kind = st.selectbox("Event scenario", ["heavy_rain", "closure", "delay", "small_delay", "free_time", "small_weather_change"],
                format_func=lambda k: {"heavy_rain": "Simulate heavy rain", "closure": "Simulate activity closure",
                    "delay": "Simulate 45 minute delay", "free_time": "Simulate free time",
                    "small_delay": "Simulate 20 minute delay (AUTO example)",
                    "small_weather_change": "Simulate small weather change"}[k])
            if st.button("Simulate and evaluate"):
                fact = simulate_fact(trip, activity_id, kind)
                # Simulation observations are isolated from the stored live-world snapshot.
                facts = [fact]
                events = detect_events(trip, places, facts)
                if events:
                    run_event(events[0], facts, use_ai)
                    st.rerun()
                else:
                    st.info("No relevant event for this activity (for example, indoor exposure or an elapsed day).")

    if not st.session_state.demo and st.button("Refresh live weather"):
        load_weather.clear()
        location = st.session_state.location
        horizon = min(16, max(1, (trip.intent.start_date-date.today()).days+trip.intent.number_of_days))
        try:
            st.session_state.facts = load_weather(location["lat"], location["lon"], horizon)
            st.session_state.pop("evaluation", None)
            st.rerun()
        except Exception:
            st.warning("Weather unavailable; no new live facts added.")
    live_events = detect_events(trip, places, st.session_state.facts)
    if live_events:
        with st.expander("Live weather events"):
            selected_event = st.selectbox("Detected issue", range(len(live_events)),
                                          format_func=lambda i: live_events[i].description)
            if st.button("Evaluate live event"):
                run_event(live_events[selected_event], st.session_state.facts, use_ai)
                st.rerun()
    show_evaluation()
    if "undo_record" in st.session_state and st.button("Undo last change"):
        try:
            record = st.session_state.undo_record
            st.session_state.trip = undo(trip, record)
            record_feedback(taste, Feedback(record.candidate_id, "undone"))
            st.session_state.pop("undo_record")
            st.session_state.pop("evaluation", None)
            st.rerun()
        except ValueError as error:
            st.error(str(error))

    show_maps = st.checkbox("Show day maps", value=False)
    show_routes = st.checkbox("Load real walking routes", value=False, disabled=st.session_state.demo)
    for day in range(1, trip.intent.number_of_days+1):
        day_date = trip.intent.start_date+timedelta(days=day-1)
        with st.expander(f"Day {day} · {day_date:%d %b %Y}", expanded=True):
            forecast = next((f for f in st.session_state.facts if f.fact_type == "weather"
                             and f.value.get("date") == day_date.isoformat() and f.is_fresh(utcnow())), None)
            if forecast:
                v = forecast.value
                st.write(f"{v.get('description', 'Forecast')} · {v.get('min_temp', '?')}–{v.get('max_temp', '?')}°C · rain {v.get('rain_probability', '?')}%")
                st.caption(f"{forecast.source} · observed {forecast.observed_at:%H:%M UTC}")
            else:
                st.caption("No fresh weather forecast for this date.")
            activities = sorted((a for a in trip.itinerary if a.day == day), key=lambda a: a.start_time)
            if not activities:
                st.write("No activities scheduled.")
            for a in activities:
                st.write(f"**{a.start_time} · {a.name}** · {a.duration} min · {a.state.value}")
                st.caption(f"{a.id} · {a.category} · {places[a.place_id].source} · {a.reason}")
                with st.expander(f"Importance and controls · {a.name}"):
                    with st.form(f"activity:{st.session_state.trip_instance}:{a.id}:{trip.revision}"):
                        importance = st.slider("Importance", 1, 10, a.importance_score)
                        must_do = st.checkbox("Must-do", value=a.priority == Priority.MUST_DO)
                        priority = st.selectbox("Other priority", ["important", "flexible", "optional"],
                            index=["important", "flexible", "optional"].index(a.priority.value if a.priority != Priority.MUST_DO else "important"))
                        locked = st.checkbox("Lock activity", value=a.locked)
                        booked = st.checkbox("Booked (user-provided)", value=a.booked)
                        paid = st.checkbox("Paid (user-provided)", value=a.paid)
                        fixed = st.checkbox("Fixed time", value=a.fixed_time)
                        movable = st.checkbox("Movable", value=a.movable)
                        across = st.checkbox("Can move to another day", value=a.movable_to_other_day)
                        removable = st.checkbox("Removable", value=a.removable)
                        reason = st.text_input("Why this matters", value=a.reason)
                        status = st.selectbox("Activity status", [s.value for s in ActivityStatus],
                                              index=list(ActivityStatus).index(a.state))
                        if st.form_submit_button("Save activity"):
                            if status == "current" and any(x.state == ActivityStatus.CURRENT and x.id != a.id for x in trip.itinerary):
                                st.error("Finish the current activity before starting another.")
                            else:
                                a.importance_score = importance
                                a.priority = Priority.MUST_DO if must_do else Priority(priority)
                                trip.intent.must_do_place_ids = [pid for pid in trip.intent.must_do_place_ids if pid != a.place_id]
                                if must_do:
                                    trip.intent.must_do_place_ids.append(a.place_id)
                                a.locked, a.booked, a.paid, a.fixed_time = locked, booked, paid, fixed
                                a.movable, a.movable_to_other_day = movable, across
                                a.removable, a.reason, a.state = removable and not must_do, reason, ActivityStatus(status)
                                trip.revision += 1
                                record_feedback(taste, Feedback(f"activity:{a.id}", "edited", context={"activity_id": a.id}))
                                st.rerun()
            active = [a for a in activities if a.state not in {ActivityStatus.CANCELLED, ActivityStatus.SKIPPED}]
            route = None
            if show_routes and not st.session_state.demo and len(active) >= 2:
                try:
                    route = load_route(tuple((a.lat, a.lon) for a in active))
                    if route:
                        st.write(f"Walking: {format_distance(route['distance_m'])} · {format_duration(route['duration_s'])}")
                    else:
                        st.caption("No walking route returned.")
                except Exception:
                    st.warning("Walking route unavailable; itinerary is retained.")
            if show_maps and active:
                day_map = folium.Map(location=[active[0].lat, active[0].lon], zoom_start=13)
                for index, a in enumerate(active, 1):
                    folium.Marker([a.lat, a.lon], tooltip=f"{index}. {escape(a.name)}",
                                  popup=f"{escape(a.start_time)} · {escape(a.name)}").add_to(day_map)
                if route:
                    folium.PolyLine(route["route_points"]).add_to(day_map)
                day_map.fit_bounds([[a.lat, a.lon] for a in active])
                st_folium(day_map, height=350, returned_objects=[], key=f"map:{day}:{trip.revision}")
    with st.expander("Learning evidence (session only)"):
        st.json(taste.evidence)


if __name__ == "__main__":
    main()
