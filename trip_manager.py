"""Orchestration, stale-decision protection and reversible local application."""
from copy import deepcopy
from dataclasses import dataclass

from autonomy_engine import assess_autonomy
from candidate_generator import candidates_with_ai
from constraints import patched_trip, validate_candidate
from decision_engine import decide
from trip_models import Action, Autonomy, DecisionContext, utcnow


@dataclass
class Evaluation:
    context: DecisionContext
    decision: object
    autonomy: object
    generation_message: str
    applied: bool = False
    dismissed: bool = False


@dataclass
class UndoRecord:
    before: object
    after: object
    candidate_id: str


def evaluate(context: DecisionContext, use_ai=False) -> Evaluation:
    snapshot = deepcopy(context)
    candidates, message = candidates_with_ai(snapshot, use_ai)
    # Use actual evaluation time after a potentially slow network request.
    snapshot.now = utcnow()
    decision = decide(snapshot, candidates)
    return Evaluation(snapshot, decision, assess_autonomy(snapshot, decision), message)


def apply_evaluation(trip, evaluation: Evaluation, approved=False, now=None):
    if evaluation.applied or evaluation.dismissed:
        raise ValueError("This decision was already handled")
    if trip != evaluation.context.trip:
        raise ValueError("Trip changed since evaluation; evaluate again")
    if evaluation.autonomy.decision == Autonomy.ASK and not approved:
        raise ValueError("Explicit approval is required")
    if evaluation.autonomy.decision not in {Autonomy.AUTO, Autonomy.ASK}:
        raise ValueError("This decision cannot be applied")
    c = evaluation.decision.selected.candidate
    context = deepcopy(evaluation.context)
    context.now = now or utcnow()
    errors = validate_candidate(context, c)
    if errors:
        raise ValueError("; ".join(errors))
    updated = patched_trip(context, c)
    updated.revision += 1
    evaluation.applied = True
    return updated, UndoRecord(deepcopy(trip), deepcopy(updated), c.candidate_id)


def undo(trip, record: UndoRecord):
    if trip != record.after:
        raise ValueError("Trip changed since application; undo would overwrite newer edits")
    restored = deepcopy(record.before)
    restored.revision = trip.revision+1
    return restored


def explain(evaluation):
    selected = evaluation.decision.selected
    if not selected:
        return {"why": evaluation.decision.reasons, "what_changed": [], "can_be_undone": False}
    c = selected.candidate
    trip = evaluation.context.trip
    confidence = min(f.confidence for f in evaluation.context.facts if f.id in evaluation.context.event.facts_used)
    return {
        "what_changed": c.proposed_changes,
        "why_it_matters": evaluation.context.event.description,
        "why_selected": evaluation.decision.reasons + selected.reasons,
        "facts_used": [f for f in evaluation.context.facts if f.id in c.facts_used],
        "unchanged_activity_ids": [a.id for a in trip.itinerary if a.id not in c.affected_activity_ids],
        "confidence": confidence,
        "can_be_undone": c.action_type != Action.KEEP,
        "assumptions": c.assumptions,
        "proposal_reasoning_unverified": c.reasoning,
    }
