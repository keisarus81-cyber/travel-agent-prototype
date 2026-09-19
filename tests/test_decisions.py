from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import unittest

from autonomy_engine import assess_autonomy
from candidate_generator import generate_candidates
from constraints import validate_candidate
from decision_engine import decide, score_candidate
from event_detector import detect_events, simulate_fact
from learning import Feedback, record_feedback
from planning import demo_trip, create_initial_trip, apply_initial_assignments
from trip_manager import evaluate, apply_evaluation, undo
from trip_models import (Action, ActivityStatus, Autonomy, Candidate, Change, DecisionContext,
                         Dependency, LiveFact, Priority, Relation, TasteProfile, utcnow)


def context(kind="heavy_rain", target="a1"):
    trip, places = demo_trip()
    now = utcnow()
    fact = simulate_fact(trip, target, kind, now)
    event = detect_events(trip, places, [fact], now)[0]
    return DecisionContext(trip, TasteProfile(), places, [fact], event, now)


def replacement(ctx):
    return next(c for c in generate_candidates(ctx) if c.action_type == Action.REPLACE)


class DecisionTests(unittest.TestCase):
    def test_optional_outdoor_heavy_rain_local_replacement(self):
        ctx = context()
        result = decide(ctx, generate_candidates(ctx))
        self.assertEqual(result.selected.candidate.action_type, Action.REPLACE)
        self.assertEqual(result.selected.candidate.affected_activity_ids, ["a1"])
        self.assertEqual(assess_autonomy(ctx, result).decision, Autonomy.ASK)

    def test_must_do_booked_paid_protected(self):
        ctx = context(target="a2")
        result = decide(ctx, generate_candidates(ctx))
        self.assertEqual(result.outcome, "NO_CHANGE")
        self.assertTrue(validate_candidate(ctx, replacement(ctx)))

    def test_small_weather_change_no_change(self):
        ctx = context("small_weather_change")
        self.assertEqual(decide(ctx, generate_candidates(ctx)).outcome, "NO_CHANGE")

    def test_locked_never_silently_changed(self):
        ctx = context()
        ctx.trip.itinerary[0].locked = True
        self.assertTrue(validate_candidate(ctx, replacement(ctx)))
        self.assertEqual(decide(ctx, generate_candidates(ctx)).outcome, "NO_CHANGE")

    def test_local_apply_preserves_unrelated_and_undo(self):
        ctx = context()
        before = deepcopy(ctx.trip)
        evaluation = evaluate(ctx)
        updated, record = apply_evaluation(ctx.trip, evaluation, approved=True)
        self.assertEqual(updated.itinerary[1:], before.itinerary[1:])
        self.assertEqual(ctx.trip, before)
        self.assertNotEqual(updated.itinerary[0].place_id, before.itinerary[0].place_id)
        restored = undo(updated, record)
        self.assertEqual(restored.itinerary, before.itinerary)
        self.assertGreater(restored.revision, updated.revision)

    def test_disruption_penalty_is_large_and_increases(self):
        ctx = context()
        ctx.trip.intent.number_of_days = 3
        one = Candidate("one", Action.MOVE_DAY, ["a1"], [Change("a1", day=2, start_time="15:00")], "", facts_used=ctx.event.facts_used)
        two = Candidate("two", Action.MOVE_DAY, ["a1"], [Change("a1", day=3, start_time="15:00")], "", facts_used=ctx.event.facts_used)
        a, b = score_candidate(ctx, one), score_candidate(ctx, two)
        self.assertTrue(a.valid and b.valid)
        self.assertLess(a.breakdown["disruption_penalty"], -50)
        self.assertLess(b.breakdown["disruption_penalty"], a.breakdown["disruption_penalty"])

    def test_missing_facts_do_not_create_event_or_gain(self):
        ctx = context()
        self.assertEqual(detect_events(ctx.trip, ctx.places, []), [])
        ctx.facts = []
        self.assertTrue(validate_candidate(ctx, replacement(ctx)))

    def test_unknown_fact_reference_rejected(self):
        ctx = context()
        candidate = replacement(ctx)
        candidate.facts_used.append("invented-opening-time")
        self.assertFalse(score_candidate(ctx, candidate).valid)

    def test_unknown_place_rejected(self):
        ctx = context()
        c = Candidate("fake", Action.REPLACE, ["a1"], [Change("a1", replacement_place_id="imaginary")], "", facts_used=ctx.event.facts_used)
        self.assertFalse(score_candidate(ctx, c).valid)

    def test_rejection_is_evidence_not_profile_rewrite(self):
        profile = TasteProfile(preferred_categories=["museum"], crowd_preference="unspecified")
        record_feedback(profile, Feedback("candidate", "rejected", "Too crowded"))
        self.assertEqual(profile.preferred_categories, ["museum"])
        self.assertEqual(profile.crowd_preference, "unspecified")
        self.assertEqual(profile.evidence[0]["outcome"], "rejected")

    def test_closure_of_protected_activity_blocks(self):
        ctx = context("closure", "a2")
        decision = decide(ctx, generate_candidates(ctx))
        self.assertEqual(decision.outcome, "BLOCK")
        self.assertEqual(assess_autonomy(ctx, decision).decision, Autonomy.BLOCK)

    def test_closure_optional_can_replace_but_not_keep(self):
        ctx = context("closure")
        decision = decide(ctx, generate_candidates(ctx))
        self.assertFalse(decision.options[0].valid)
        self.assertEqual(decision.selected.candidate.action_type, Action.REPLACE)

    def test_45_minute_delay_requires_approval(self):
        ctx = context("delay")
        decision = decide(ctx, generate_candidates(ctx))
        self.assertEqual(decision.selected.candidate.action_type, Action.SHIFT)
        self.assertEqual(assess_autonomy(ctx, decision).decision, Autonomy.ASK)

    def test_small_delay_can_auto_apply(self):
        ctx = context("delay")
        ctx.facts = [replace(ctx.facts[0], value={"delay_minutes": 20})]
        ctx.event = detect_events(ctx.trip, ctx.places, ctx.facts, ctx.now)[0]
        evaluation = evaluate(ctx)
        self.assertEqual(evaluation.autonomy.decision, Autonomy.AUTO)
        updated, _ = apply_evaluation(ctx.trip, evaluation)
        self.assertEqual(updated.itinerary[0].start_time, "10:20")

    def test_approval_is_required_and_only_applied_once(self):
        ctx = context()
        evaluation = evaluate(ctx)
        with self.assertRaises(ValueError):
            apply_evaluation(ctx.trip, evaluation)
        apply_evaluation(ctx.trip, evaluation, approved=True)
        with self.assertRaises(ValueError):
            apply_evaluation(ctx.trip, evaluation, approved=True)

    def test_stale_approval_rejected_after_lock(self):
        ctx = context()
        evaluation = evaluate(ctx)
        ctx.trip.itinerary[0].locked = True
        with self.assertRaises(ValueError):
            apply_evaluation(ctx.trip, evaluation, approved=True)

    def test_expired_facts_rejected_at_application(self):
        ctx = context()
        evaluation = evaluate(ctx)
        with self.assertRaises(ValueError):
            apply_evaluation(ctx.trip, evaluation, approved=True, now=ctx.now+timedelta(hours=1))

    def test_undo_does_not_overwrite_new_edits(self):
        ctx = context()
        updated, record = apply_evaluation(ctx.trip, evaluate(ctx), approved=True)
        updated.itinerary[1].importance_score = 7
        with self.assertRaises(ValueError):
            undo(updated, record)

    def test_dependencies_reject_area_or_order_violation(self):
        ctx = context("delay")
        ctx.trip.itinerary[0].dependencies = [Dependency(Relation.BEFORE, "a2")]
        candidate = Candidate("late", Action.SHIFT, ["a1"], [Change("a1", start_time="15:00")], "", facts_used=ctx.event.facts_used)
        self.assertIn("Dependency BEFORE violated: a1", validate_candidate(ctx, candidate))

    def test_overlaps_rejected(self):
        ctx = context("delay")
        c = Candidate("overlap", Action.SHIFT, ["a1"], [Change("a1", start_time="13:30")], "", facts_used=ctx.event.facts_used)
        self.assertTrue(any("overlap" in x for x in validate_candidate(ctx, c)))

    def test_fixed_time_cannot_move(self):
        ctx = context("delay")
        ctx.trip.itinerary[0].fixed_time = True
        self.assertEqual(decide(ctx, generate_candidates(ctx)).outcome, "NO_CHANGE")

    def test_completed_activity_cannot_be_replanned(self):
        ctx = context()
        ctx.trip.itinerary[0].state = ActivityStatus.COMPLETED
        self.assertFalse(score_candidate(ctx, replacement(ctx)).valid)

    def test_move_day_without_forecast_has_no_weather_gain(self):
        ctx = context()
        c = Candidate("tomorrow", Action.MOVE_DAY, ["a1"], [Change("a1", day=2, start_time="15:00")], "", facts_used=ctx.event.facts_used)
        score = score_candidate(ctx, c)
        self.assertEqual(score.breakdown["context_match"], -95)

    def test_bad_action_cannot_hide_in_shift(self):
        ctx = context("delay")
        c = Candidate("hidden", Action.SHIFT, ["a1"], [Change("a1", replacement_place_id="demo-museum")], "", facts_used=ctx.event.facts_used)
        self.assertFalse(score_candidate(ctx, c).valid)

    def test_removed_mustdo_and_spending_not_executable(self):
        ctx = context(target="a2")
        for action in (Action.SPEND, Action.REMOVE, Action.CANCEL_RESERVATION):
            c = Candidate("unsafe", action, ["a2"], [], "", facts_used=ctx.event.facts_used)
            self.assertFalse(score_candidate(ctx, c).valid)

    def test_forged_event_severity_rejected(self):
        ctx = context("small_weather_change")
        ctx.event = replace(ctx.event, severity=1)
        self.assertFalse(score_candidate(ctx, replacement(ctx)).valid)

    def test_fact_expiry_and_future_observations(self):
        ctx = context()
        for fact in [replace(ctx.facts[0], valid_until=ctx.now),
                     replace(ctx.facts[0], observed_at=ctx.now+timedelta(minutes=1))]:
            self.assertEqual(detect_events(ctx.trip, ctx.places, [fact], ctx.now), [])

    def test_trip_intent_overrides_taste(self):
        trip, places = demo_trip()
        trip.intent.number_of_days = 1
        trip.intent.interests = ["park"]
        built = create_initial_trip(trip.intent, TasteProfile(preferred_categories=["museum"]), places, (41.90, 12.48))
        self.assertEqual(built.itinerary[0].category, "park")

    def test_initial_ai_assignments_cannot_invent_place(self):
        trip, places = demo_trip()
        for a in trip.itinerary:
            a.booked = a.paid = False
        with self.assertRaises(ValueError):
            apply_initial_assignments(trip, places, [{"activity_id": a.id, "place_id": "fake"} for a in trip.itinerary])

    def test_intent_must_do_protects_even_if_activity_flag_is_inconsistent(self):
        ctx = context()
        ctx.trip.intent.must_do_place_ids = [ctx.trip.itinerary[0].place_id]
        self.assertFalse(score_candidate(ctx, replacement(ctx)).valid)

    def test_initial_builder_does_not_share_mutable_intent(self):
        trip, places = demo_trip()
        built = create_initial_trip(trip.intent, TasteProfile(), places, (41.9, 12.48))
        trip.intent.must_do_place_ids.append("demo-park")
        self.assertEqual(built.intent.must_do_place_ids, [])

    def test_known_closed_replacement_rejected(self):
        ctx = context()
        c = replacement(ctx)
        ctx.facts.append(LiveFact("closed-replacement", "closure",
            {"closed": True, "place_id": c.proposed_changes[0].replacement_place_id},
            "User report", 1, ctx.now, ctx.now+timedelta(hours=1)))
        self.assertFalse(score_candidate(ctx, c).valid)

    def test_fresh_cited_forecast_can_support_day_move(self):
        ctx = context()
        ctx.facts.append(LiveFact("tomorrow", "weather", {
            "date": (ctx.trip.intent.start_date+timedelta(days=1)).isoformat(), "rain_probability": 0},
            "Test forecast", 0.9, ctx.now, ctx.now+timedelta(hours=1)))
        c = Candidate("tomorrow", Action.MOVE_DAY, ["a1"], [Change("a1", day=2, start_time="15:00")], "",
                      facts_used=ctx.event.facts_used.copy())
        self.assertEqual(score_candidate(ctx, c).breakdown["context_match"], -95)
        c.facts_used.append("tomorrow")
        self.assertEqual(score_candidate(ctx, c).breakdown["context_match"], 0)


if __name__ == "__main__":
    unittest.main()
