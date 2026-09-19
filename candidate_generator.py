"""Local alternatives, plus optional Responses API proposals; no state mutations."""
from datetime import timedelta
from trip_models import Action, Candidate, Change, DecisionContext
from planning import minutes, time_text, distance_km


def generate_candidates(context: DecisionContext) -> list[Candidate]:
    event, trip = context.event, context.trip
    target = next(a for a in trip.itinerary if a.id == event.activity_id)
    facts = event.facts_used
    candidates = [Candidate("keep", Action.KEEP, [], [], "Avoid unnecessary disruption.", facts_used=facts)]
    if event.event_type in {"rain", "closure"}:
        used = {a.place_id for a in trip.itinerary}
        alternatives = sorted((p for p in context.places.values() if p.id not in used),
                              key=lambda p: (distance_km((target.lat, target.lon), (p.lat, p.lon)), p.id))
        for place in alternatives[:8]:
            if event.event_type == "rain" and place.environment != "indoor":
                continue
            candidates.append(Candidate(f"replace:{place.id}", Action.REPLACE, [target.id],
                [Change(target.id, replacement_place_id=place.id)],
                "Replace only the affected activity with a supplied nearby place.",
                ["Opening hours, admission cost and availability are unverified.",
                 f"Exposure classification: {place.environment_source}."], facts))
        for other in trip.remaining_activities:
            if other.id == target.id:
                continue
            if context.places[other.place_id].environment == "indoor":
                candidates.append(Candidate(f"swap:{other.id}", Action.SWAP, [target.id, other.id],
                    [Change(target.id, other.day, other.start_time), Change(other.id, target.day, target.start_time)],
                    "Exchange two slots while retaining both activities.",
                    ["Opening hours and availability are unverified."], facts))
        for day in range(trip.current_day, trip.intent.number_of_days+1):
            if day != target.day:
                target_date = (trip.intent.start_date + timedelta(days=day-1)).isoformat()
                move_facts = list(dict.fromkeys(facts + [f.id for f in context.facts
                    if f.is_fresh(context.now) and f.fact_type == "weather" and f.value.get("date") == target_date]))
                candidates.append(Candidate(f"move:{day}", Action.MOVE_DAY, [target.id],
                    [Change(target.id, day=day)], "Move only the affected activity to another day.",
                    ["Opening hours and availability are unverified."], move_facts))
    if event.event_type in {"delay", "free_time"}:
        fact = next(f for f in context.facts if f.id in facts)
        offset = int(fact.value.get("delay_minutes", -fact.value.get("minutes", 0)))
        offsets = [offset] if offset > 0 else [offset, -min(15, abs(offset))]
        for delta in offsets:
            new_time = minutes(target.start_time) + delta
            if 0 <= new_time < 1440:
                candidates.append(Candidate(f"shift:{delta}", Action.SHIFT, [target.id],
                    [Change(target.id, start_time=time_text(new_time))],
                    "Adjust one flexible activity to the reported timing change.", facts_used=facts))
    return candidates


def candidates_with_ai(context: DecisionContext, use_ai=False):
    candidates = generate_candidates(context)
    message = "Local candidates; no OpenAI request."
    if use_ai:
        from ai_planner import propose_candidates
        result = propose_candidates(context)
        candidates.extend(result["candidates"])
        message = result["message"]
    return candidates, message
