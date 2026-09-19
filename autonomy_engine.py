"""Action-level policies. No external side effects are implemented."""
from dataclasses import dataclass
from planning import minutes
from trip_models import Action, Autonomy, Priority


@dataclass(frozen=True)
class AutonomyPolicy:
    small_shift_minutes: int = 30
    minimum_confidence: float = 0.8


@dataclass(frozen=True)
class AutonomyResult:
    decision: Autonomy
    reason: str


def assess_autonomy(context, decision, policy=None):
    policy = policy or AutonomyPolicy()
    if decision.selected is None or not decision.selected.valid:
        return AutonomyResult(Autonomy.BLOCK, "No validated option; manual intervention required.")
    c = decision.selected.candidate
    if c.action_type == Action.KEEP:
        return AutonomyResult(Autonomy.INFORM, "The useful improvement does not justify changing the plan.")
    if c.action_type in {Action.SPEND, Action.CANCEL_RESERVATION, Action.REMOVE, Action.ROUTE}:
        return AutonomyResult(Autonomy.BLOCK, "This action is not executable by this prototype.")
    old = {a.id: a for a in context.trip.itinerary}
    if any(old[x].locked for x in c.affected_activity_ids):
        return AutonomyResult(Autonomy.BLOCK, "Locked activities cannot be changed.")
    protected = any(old[x].priority in {Priority.IMPORTANT, Priority.MUST_DO}
                    or old[x].booked or old[x].paid or x in context.trip.reservations
                    for x in c.affected_activity_ids)
    confidence = min(f.confidence for f in context.facts if f.id in context.event.facts_used)
    if (c.action_type == Action.SHIFT and not protected and not c.assumptions
            and confidence >= policy.minimum_confidence
            and all(abs(minutes(ch.start_time or old[ch.activity_id].start_time)
                        -minutes(old[ch.activity_id].start_time)) <= policy.small_shift_minutes
                    for ch in c.proposed_changes)):
        return AutonomyResult(Autonomy.AUTO, "Small, reversible timing adjustment to a flexible activity.")
    return AutonomyResult(Autonomy.ASK, "Approval required for replacement, protected activity, larger movement or uncertainty.")
