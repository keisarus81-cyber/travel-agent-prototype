"""Hard constraints and patch application shared by scoring and execution."""
from copy import deepcopy

from planning import distance_km, estimated_walking_minutes, minutes
from trip_models import Action, ActivityStatus, Candidate, DecisionContext, Priority, Relation


def patched_trip(context: DecisionContext, candidate: Candidate):
    result = deepcopy(context.trip)
    indexed = {a.id: a for a in result.itinerary}
    for change in candidate.proposed_changes:
        activity = indexed[change.activity_id]
        if change.day is not None:
            activity.day = change.day
        if change.start_time is not None:
            activity.start_time = change.start_time
        if change.replacement_place_id is not None:
            place = context.places[change.replacement_place_id]
            for name in ("name", "category", "lat", "lon"):
                setattr(activity, name, getattr(place, name))
            activity.place_id = place.id
    return result


def schedule_errors(trip):
    errors = []
    active = [a for a in trip.itinerary if a.state not in {ActivityStatus.SKIPPED, ActivityStatus.CANCELLED}]
    ids = {a.id: a for a in active}
    if len(ids) != len(active):
        errors.append("Duplicate activity IDs")
    for a in active:
        try:
            start = minutes(a.start_time)
            if type(a.day) is not int or not 1 <= a.day <= trip.intent.number_of_days or start+a.duration > 1440:
                errors.append(f"Invalid schedule for {a.id}")
            if a.earliest_start and start < minutes(a.earliest_start):
                errors.append(f"Earlier than permitted: {a.id}")
            if a.latest_start and start > minutes(a.latest_start):
                errors.append(f"Later than permitted: {a.id}")
            for dep in a.dependencies:
                other = ids.get(dep.activity_id)
                if not other:
                    errors.append(f"Missing dependency: {dep.activity_id}")
                    continue
                at, bt = a.day*1440+start, other.day*1440+minutes(other.start_time)
                failed = ((dep.relation == Relation.AFTER and at < bt+other.duration)
                          or (dep.relation == Relation.BEFORE and at+a.duration > bt)
                          or (dep.relation == Relation.SAME_DAY and a.day != other.day)
                          or (dep.relation == Relation.SAME_AREA and
                              distance_km((a.lat, a.lon), (other.lat, other.lon)) > 2))
                if failed:
                    errors.append(f"Dependency {dep.relation.value} violated: {a.id}")
        except (ValueError, TypeError):
            errors.append(f"Invalid time for {a.id}")
    if errors:
        return errors
    for day in range(1, trip.intent.number_of_days+1):
        ordered = sorted((a for a in active if a.day == day), key=lambda a: a.start_time)
        for a, b in zip(ordered, ordered[1:]):
            available = minutes(b.start_time) - minutes(a.start_time) - a.duration
            if available < 0:
                errors.append(f"Activities overlap: {a.id}, {b.id}")
                continue
            # Only forecast transfers to upcoming activities. Historical and
            # completed legs cannot be reconstructed from scheduled times.
            if (a.state not in {ActivityStatus.PLANNED, ActivityStatus.CURRENT}
                    or b.state != ActivityStatus.PLANNED
                    or day < trip.current_day
                    or (day == trip.current_day and minutes(b.start_time) < minutes(trip.current_time))):
                continue
            try:
                required = estimated_walking_minutes((a.lat, a.lon), (b.lat, b.lon))
            except (ValueError, TypeError):
                errors.append(f"Invalid walking coordinates: {a.id}, {b.id}")
                continue
            if available < required:
                errors.append(f"Insufficient estimated walking time: {a.id} -> {b.id}; "
                              f"available {available} min, estimated {required} min")
    return errors


def validate_candidate(context: DecisionContext, candidate: Candidate) -> list[str]:
    from event_detector import detect_events
    errors = []
    detected = {e.id: e for e in detect_events(context.trip, context.places, context.facts, context.now)}
    if detected.get(context.event.id) != context.event:
        return ["Event is stale, unsupported, or inconsistent with supplied facts"]
    fresh = {f.id for f in context.facts if f.is_fresh(context.now)}
    if not set(candidate.facts_used) <= fresh or not set(context.event.facts_used) <= set(candidate.facts_used):
        errors.append("Missing, stale or invented fact reference")
    if candidate.action_type in {Action.REMOVE, Action.SPEND, Action.CANCEL_RESERVATION, Action.ROUTE}:
        return errors + ["This prototype cannot execute removal, purchases, cancellation or route-only patches"]
    if candidate.action_type == Action.KEEP:
        if candidate.proposed_changes or candidate.affected_activity_ids:
            errors.append("KEEP cannot contain changes")
        if context.event.event_type == "closure":
            errors.append("Keeping a confirmed closed activity is infeasible")
        errors.extend(schedule_errors(context.trip))
        return errors
    changes = candidate.proposed_changes
    ids = [c.activity_id for c in changes]
    if (not changes or len(ids) != len(set(ids)) or set(ids) != set(candidate.affected_activity_ids)
            or context.event.activity_id not in ids):
        return errors + ["Changes must match unique affected IDs and address the event"]
    current = {a.id: a for a in context.trip.itinerary}
    if not set(ids) <= current.keys():
        return errors + ["Unknown activity ID"]
    if candidate.action_type != Action.SWAP and len(changes) != 1:
        errors.append("Only local single-activity changes or two-activity swaps are supported")
    if candidate.action_type == Action.SWAP and len(changes) != 2:
        errors.append("Swap must affect exactly two activities")
    if context.event.event_type == "closure" and candidate.action_type != Action.REPLACE:
        errors.append("A time change cannot resolve a closure without reopening evidence")
    for c in changes:
        a = current[c.activity_id]
        if a.locked or a.state != ActivityStatus.PLANNED:
            errors.append(f"Locked or no longer planned: {a.id}")
        if c.day is not None and (type(c.day) is not int or c.day < context.trip.current_day):
            errors.append("Cannot move into an elapsed day")
        schedule_change = ((c.day is not None and c.day != a.day)
                           or (c.start_time is not None and c.start_time != a.start_time))
        if schedule_change and (not a.movable or a.fixed_time):
            errors.append(f"Activity has fixed timing: {a.id}")
        if c.day is not None and c.day != a.day and not a.movable_to_other_day:
            errors.append(f"Cross-day movement prohibited: {a.id}")
        if c.replacement_place_id is not None:
            if candidate.action_type != Action.REPLACE:
                errors.append("Replacement is inconsistent with action type")
            if (a.priority == Priority.MUST_DO or a.place_id in context.trip.intent.must_do_place_ids
                    or a.booked or a.paid or not a.removable
                    or a.id in context.trip.reservations):
                errors.append(f"Protected activity cannot be replaced: {a.id}")
            if c.replacement_place_id not in context.places:
                errors.append("Unknown replacement place; facts cannot be invented")
            if c.replacement_place_id in context.trip.intent.avoid_place_ids:
                errors.append("Replacement is explicitly avoided")
            for fact in context.facts:
                if (fact.is_fresh(context.now) and fact.fact_type == "closure"
                        and fact.value.get("place_id") == c.replacement_place_id
                        and fact.value.get("closed") is True):
                    errors.append("Replacement place has a known closure")
        if candidate.action_type == Action.REPLACE and (c.replacement_place_id is None or schedule_change):
            errors.append("Replacement must retain the slot and specify a place")
        if candidate.action_type == Action.SHIFT and c.day is not None and c.day != a.day:
            errors.append("Timing shift must stay on the same day")
        if candidate.action_type == Action.MOVE_DAY and (c.day is None or c.day == a.day):
            errors.append("Day movement must change the day")
    if errors:
        return errors
    try:
        updated = patched_trip(context, candidate)
        errors.extend(schedule_errors(updated))
        if candidate.action_type == Action.SWAP:
            old = [current[c.activity_id] for c in changes]
            new = {a.id: a for a in updated.itinerary}
            if any((new[old[i].id].day, new[old[i].id].start_time) !=
                   (old[1-i].day, old[1-i].start_time) for i in (0, 1)):
                errors.append("Swap must exchange the original slots exactly")
        if updated.itinerary == context.trip.itinerary:
            errors.append("No-op changes must use KEEP")
        if len({a.place_id for a in updated.itinerary}) != len(updated.itinerary):
            errors.append("Duplicate place in itinerary")
        for a in updated.itinerary:
            if a.id in ids and (a.day, minutes(a.start_time)) < (context.trip.current_day, minutes(context.trip.current_time)):
                errors.append("Cannot schedule before the current trip time")
    except (ValueError, TypeError, KeyError):
        errors.append("Malformed candidate patch")
    return errors
