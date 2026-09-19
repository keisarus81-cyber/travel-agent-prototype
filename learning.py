"""Append evidence; never infer a permanent preference from one response."""
from dataclasses import dataclass, field
from trip_models import TasteProfile, utcnow, to_data


@dataclass
class Feedback:
    candidate_id: str
    outcome: str
    comment: str = ""
    rating: int | None = None
    context: dict = field(default_factory=dict)


def record_feedback(profile: TasteProfile, feedback: Feedback):
    if feedback.outcome not in {"accepted", "rejected", "edited", "undone", "rating"}:
        raise ValueError("Unsupported feedback outcome")
    if feedback.rating is not None and not 1 <= feedback.rating <= 5:
        raise ValueError("Rating must be 1–5")
    profile.evidence.append({**to_data(feedback), "recorded_at": utcnow().isoformat()})
