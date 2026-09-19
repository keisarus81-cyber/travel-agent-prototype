"""Shared domain models. No API calls or UI dependencies."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Priority(str, Enum):
    MUST_DO = "must_do"
    IMPORTANT = "important"
    FLEXIBLE = "flexible"
    OPTIONAL = "optional"


class ActivityStatus(str, Enum):
    PLANNED = "planned"
    CURRENT = "current"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class Relation(str, Enum):
    AFTER = "AFTER"
    BEFORE = "BEFORE"
    SAME_DAY = "SAME_DAY"
    SAME_AREA = "SAME_AREA"


class Action(str, Enum):
    KEEP = "KEEP_CURRENT_PLAN"
    SHIFT = "SHIFT_ACTIVITY"
    SWAP = "SWAP_ACTIVITIES"
    REPLACE = "REPLACE_ACTIVITY"
    MOVE_DAY = "MOVE_ACTIVITY_DAY"
    REMOVE = "REMOVE_ACTIVITY"
    CANCEL_RESERVATION = "CANCEL_RESERVATION"
    SPEND = "SPEND_MONEY"
    ROUTE = "ADJUST_ROUTE"


class Autonomy(str, Enum):
    AUTO = "AUTO"
    ASK = "ASK"
    INFORM = "INFORM"
    BLOCK = "BLOCK"


@dataclass
class TasteProfile:
    preferred_categories: list[str] = field(default_factory=list)
    food_preferences: list[str] = field(default_factory=list)
    local_preference: str = "unspecified"
    crowd_preference: str = "unspecified"
    typical_budget: str = "medium"
    preferred_pace: str = "balanced"
    walking_tolerance_km: float = 5.0
    evidence: list[dict] = field(default_factory=list)


@dataclass
class TripIntent:
    destination: str
    start_date: date
    number_of_days: int = 3
    travelers: int = 2
    budget: str = "medium"
    pace: str = "balanced"
    interests: list[str] = field(default_factory=list)
    notes: str = ""
    low_walking: bool = False
    romantic_trip: bool = False
    family_trip: bool = False
    food_priority: bool = False
    strict_budget: bool = False
    must_do_place_ids: list[str] = field(default_factory=list)
    avoid_place_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Place:
    id: str
    name: str
    category: str
    lat: float
    lon: float
    environment: str = "unknown"
    environment_source: str = "unknown"
    source: str = "OpenStreetMap"


@dataclass(frozen=True)
class Dependency:
    relation: Relation
    activity_id: str


@dataclass
class Activity:
    id: str
    place_id: str
    name: str
    category: str
    lat: float
    lon: float
    day: int
    start_time: str
    duration: int = 60  # planned minutes, not an API claim
    importance_score: int = 5
    priority: Priority = Priority.FLEXIBLE
    reason: str = "Initial planning preference"
    important_for: list[str] = field(default_factory=list)
    booked: bool = False
    paid: bool = False
    movable: bool = True
    movable_to_other_day: bool = True
    removable: bool = True
    fixed_time: bool = False
    earliest_start: str | None = None
    latest_start: str | None = None
    locked: bool = False
    state: ActivityStatus = ActivityStatus.PLANNED
    dependencies: list[Dependency] = field(default_factory=list)

    def __post_init__(self):
        if not 1 <= self.importance_score <= 10:
            raise ValueError("Importance must be between 1 and 10")
        if self.duration <= 0 or self.day < 1:
            raise ValueError("Invalid activity duration/day")


@dataclass
class TripState:
    intent: TripIntent
    itinerary: list[Activity]
    current_day: int = 1
    current_time: str = "08:00"
    current_location: tuple[float, float] | None = None
    remaining_budget: float | None = None
    free_time_minutes: int = 0
    reservations: dict[str, str] = field(default_factory=dict)
    revision: int = 0

    @property
    def current_activity(self):
        return next((a for a in self.itinerary if a.state == ActivityStatus.CURRENT), None)

    @property
    def completed_activities(self):
        return [a for a in self.itinerary if a.state == ActivityStatus.COMPLETED]

    @property
    def skipped_activities(self):
        return [a for a in self.itinerary if a.state == ActivityStatus.SKIPPED]

    @property
    def remaining_activities(self):
        return [a for a in self.itinerary if a.state == ActivityStatus.PLANNED]


@dataclass(frozen=True)
class LiveFact:
    id: str
    fact_type: str
    value: dict[str, Any]
    source: str
    confidence: float
    observed_at: datetime
    valid_until: datetime
    activity_id: str | None = None
    simulated: bool = False

    def is_fresh(self, now: datetime) -> bool:
        return (bool(self.source) and 0 < self.confidence <= 1
                and self.observed_at.tzinfo is not None
                and self.valid_until.tzinfo is not None
                and self.observed_at <= now < self.valid_until)


@dataclass(frozen=True)
class Event:
    id: str
    event_type: str
    activity_id: str
    severity: float
    description: str
    facts_used: list[str]
    simulated: bool = False


@dataclass(frozen=True)
class Change:
    activity_id: str
    day: int | None = None
    start_time: str | None = None
    replacement_place_id: str | None = None


@dataclass
class Candidate:
    candidate_id: str
    action_type: Action
    affected_activity_ids: list[str]
    proposed_changes: list[Change]
    reasoning: str
    assumptions: list[str] = field(default_factory=list)
    facts_used: list[str] = field(default_factory=list)
    origin: str = "deterministic"


@dataclass
class DecisionContext:
    trip: TripState
    taste: TasteProfile
    places: dict[str, Place]
    facts: list[LiveFact]
    event: Event
    now: datetime = field(default_factory=utcnow)


def to_data(value):
    """JSON-compatible representation for prompts, audit display and export."""
    if hasattr(value, "__dataclass_fields__"):
        return to_data(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: to_data(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_data(v) for v in value]
    return value
