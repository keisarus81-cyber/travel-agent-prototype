"""Deterministic scoring. LLM text never supplies scores or authoritative facts."""
from dataclasses import dataclass, field
from datetime import timedelta

from constraints import patched_trip, validate_candidate
from planning import distance_km, minutes
from trip_models import Action, Candidate, DecisionContext, Priority


@dataclass(frozen=True)
class ScoreWeights:
    preference_match: float = 4
    trip_intent_match: float = 8
    importance_protection: float = 3
    route_efficiency: float = 2
    context_match: float = 100
    reliability: float = 3
    cost_penalty: float = 8
    travel_penalty: float = 4
    disruption_penalty: float = 18
    risk_penalty: float = 12
    minimum_gain: float = 5


@dataclass
class ScoredCandidate:
    candidate: Candidate
    score: float
    breakdown: dict[str, float]
    valid: bool
    reasons: list[str] = field(default_factory=list)


@dataclass
class Decision:
    selected: ScoredCandidate | None
    options: list[ScoredCandidate]
    outcome: str
    reasons: list[str]


def residual_risk(context, activity, facts_used=None):
    """Risk left after a patch. No guessed improvement from missing observations."""
    event = context.event
    if event.event_type == "closure":
        original = next(a for a in context.trip.itinerary if a.id == event.activity_id)
        return 0 if activity.place_id != original.place_id else 1
    if event.event_type == "rain":
        if context.places[activity.place_id].environment == "indoor":
            return 0
        original = next(a for a in context.trip.itinerary if a.id == event.activity_id)
        if activity.day == original.day:
            return event.severity
        target_date = (context.trip.intent.start_date+timedelta(days=activity.day-1)).isoformat()
        forecasts = [f for f in context.facts if f.fact_type == "weather" and f.is_fresh(context.now)
                     and (facts_used is None or f.id in facts_used)
                     and f.value.get("date") == target_date
                     and (f.activity_id is None or f.activity_id == activity.id)
                     and isinstance(f.value.get("rain_probability"), (int, float))
                     and 0 <= f.value["rain_probability"] <= 100]
        return max((f.value["rain_probability"]/100 for f in forecasts), default=event.severity)
    original = next(a for a in context.trip.itinerary if a.id == event.activity_id)
    fact = next(f for f in context.facts if f.id in event.facts_used)
    delta = (activity.day-original.day)*1440+minutes(activity.start_time)-minutes(original.start_time)
    if event.event_type == "delay":
        delay = fact.value["delay_minutes"]
        return event.severity * max(0, (delay-delta)/delay)
    if event.event_type == "free_time":
        return event.severity * max(0, 1-max(0, -delta)/fact.value["minutes"])
    return event.severity


def route_length(activities):
    total = 0
    for day in sorted({a.day for a in activities}):
        ordered = sorted((a for a in activities if a.day == day), key=lambda a: a.start_time)
        total += sum(distance_km((a.lat, a.lon), (b.lat, b.lon)) for a, b in zip(ordered, ordered[1:]))
    return total


def score_candidate(context: DecisionContext, candidate: Candidate, weights=None) -> ScoredCandidate:
    w = weights or ScoreWeights()
    errors = validate_candidate(context, candidate)
    if errors:
        return ScoredCandidate(candidate, -1_000_000, {}, False, errors)
    updated = patched_trip(context, candidate)
    old = {a.id: a for a in context.trip.itinerary}
    new = {a.id: a for a in updated.itinerary}
    changed = [new[x] for x in candidate.affected_activity_ids]
    target = new[context.event.activity_id]
    replacement = candidate.action_type == Action.REPLACE
    interests = context.trip.intent.interests or context.taste.preferred_categories
    disruption = 0.0
    protection_loss = 0.0
    for a in changed:
        previous = old[a.id]
        disruption += 1 + abs(a.day-previous.day)*2 + abs(minutes(a.start_time)-minutes(previous.start_time))/120
        if a.place_id != previous.place_id:
            disruption += 0.5
            protection_loss += previous.importance_score
        elif previous.priority in {Priority.MUST_DO, Priority.IMPORTANT} or previous.booked or previous.paid:
            protection_loss += previous.importance_score * 0.2
    travel_delta = route_length(updated.itinerary)-route_length(context.trip.itinerary)
    confidence = min(f.confidence for f in context.facts if f.id in context.event.facts_used)
    # New destinations carry unknown availability/cost. Textual LLM assertions cannot remove this penalty.
    unknown = float(replacement or candidate.action_type in {Action.SWAP, Action.MOVE_DAY})
    breakdown = {
        "preference_match": w.preference_match * float(target.category in context.taste.preferred_categories),
        "trip_intent_match": w.trip_intent_match * float(target.category in interests),
        "importance_protection": -w.importance_protection * protection_loss,
        "route_efficiency": w.route_efficiency * min(2, max(0, -travel_delta)),
        "context_match": -w.context_match * residual_risk(context, target, candidate.facts_used) * confidence,
        "reliability": w.reliability * confidence,
        "cost_penalty": -w.cost_penalty * float(replacement) * (2 if context.trip.intent.strict_budget else 1),
        "travel_penalty": -w.travel_penalty * max(0, travel_delta) * (2 if context.trip.intent.low_walking else 1),
        "disruption_penalty": -w.disruption_penalty * disruption,
        "risk_penalty": -w.risk_penalty * (unknown + (1-confidence)),
    }
    reasons = ["Scores use application data only; route efficiency is a straight-line heuristic."]
    if unknown:
        reasons.append("Opening hours, price and availability remain unknown; user review is required.")
    if candidate.action_type != Action.KEEP and residual_risk(context, target, candidate.facts_used) >= context.event.severity:
        reasons.append("This option has no demonstrated improvement for the triggering event.")
    return ScoredCandidate(candidate, round(sum(breakdown.values()), 3),
                           {k: round(v, 3) for k, v in breakdown.items()}, True, reasons)


def decide(context: DecisionContext, candidates: list[Candidate], weights=None) -> Decision:
    w = weights or ScoreWeights()
    # Always supply the baseline ourselves, including when a model omits it.
    baseline = Candidate("keep", Action.KEEP, [], [], "Retain the current itinerary.",
                         facts_used=context.event.facts_used)
    options = [score_candidate(context, baseline, w)]
    options.extend(score_candidate(context, c, w) for c in candidates if c.action_type != Action.KEEP)
    valid = [o for o in options if o.valid]
    if not valid:
        return Decision(None, options, "BLOCK", ["No safe feasible option. Manual review is required; the itinerary is retained."])
    selected = max(valid, key=lambda o: (o.score, o.candidate.action_type == Action.KEEP,
                                        -len(o.candidate.affected_activity_ids)))
    keep = options[0]
    if keep.valid and selected.score < keep.score+w.minimum_gain:
        selected = keep
    outcome = "NO_CHANGE" if selected.candidate.action_type == Action.KEEP else "PROPOSE_CHANGE"
    return Decision(selected, options, outcome,
                    ["Keep the plan: benefit does not clear the disruption threshold." if outcome == "NO_CHANGE"
                     else "Highest deterministic score after hard constraints and disruption penalties."])
