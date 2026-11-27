"""Offline regression tests for draft walking-time feasibility."""
from datetime import date
import unittest

from constraints import schedule_errors, validate_candidate
from decision_engine import decide, score_candidate
from planning import apply_initial_assignments, create_initial_trip, estimated_walking_minutes
from tests.test_decisions import context
from trip_models import (Action, Activity, ActivityStatus, Candidate, Change, Place,
                         TasteProfile, TripIntent, TripState)


class ScheduleFeasibilityTests(unittest.TestCase):
    def make_trip(self, second_start="11:00"):
        intent = TripIntent("Test city", date.today(), number_of_days=2)
        return TripState(intent, [
            Activity("a1", "p1", "First", "park", 0, 0, 1, "10:00"),
            Activity("a2", "p2", "Second", "museum", 0, 0.01, 1, second_start),
        ])

    def test_estimate_rounds_up_and_same_coordinates_zero(self):
        self.assertEqual(estimated_walking_minutes((0, 0), (0, .01)), 21)
        self.assertEqual(estimated_walking_minutes((0, 0), (0, 0)), 0)

    def test_back_to_back_different_locations_rejected(self):
        self.assertIn("Insufficient estimated walking time: a1 -> a2; available 0 min, estimated 21 min",
                      schedule_errors(self.make_trip()))

    def test_exact_estimated_gap_allowed(self):
        self.assertEqual(schedule_errors(self.make_trip("11:21")), [])
        self.assertTrue(schedule_errors(self.make_trip("11:20")))

    def test_cross_day_and_skipped_activity_do_not_require_transfer(self):
        trip = self.make_trip()
        trip.itinerary[1].day = 2
        self.assertEqual(schedule_errors(trip), [])
        trip.itinerary[1].day = 1
        trip.itinerary[1].state = ActivityStatus.SKIPPED
        self.assertEqual(schedule_errors(trip), [])

    def test_completed_transfer_not_inferred_from_old_schedule(self):
        trip = self.make_trip()
        trip.itinerary[0].state = ActivityStatus.COMPLETED
        self.assertEqual(schedule_errors(trip), [])

    def test_shift_with_nonoverlapping_but_unreachable_slot_rejected(self):
        ctx = context("delay")
        candidate = Candidate("late", Action.SHIFT, ["a1"], [Change("a1", start_time="13:00")],
                              "", facts_used=ctx.event.facts_used)
        result = score_candidate(ctx, candidate)
        self.assertFalse(result.valid)
        self.assertTrue(any("walking time" in reason for reason in result.reasons))
        self.assertEqual(ctx.trip.itinerary[0].start_time, "10:00")

    def test_keep_infeasible_baseline_blocks_if_no_other_option(self):
        ctx = context("small_weather_change")
        ctx.trip.itinerary[1].start_time = "11:00"
        result = decide(ctx, [])
        self.assertEqual(result.outcome, "BLOCK")
        self.assertFalse(result.options[0].valid)

    def test_local_planner_skips_unreachable_slot(self):
        places = {p.id: p for p in [Place("p1", "Near", "park", 0, 0),
                                  Place("p2", "Far", "park", 0, .06)]}
        intent = TripIntent("Test city", date.today(), number_of_days=1, pace="busy")
        trip = create_initial_trip(intent, TasteProfile(), places, (0, 0))
        self.assertEqual([a.start_time for a in trip.itinerary], ["09:00", "13:30"])
        self.assertEqual(schedule_errors(trip), [])

    def test_local_planner_does_not_silently_drop_unreachable_must_do(self):
        places = {p.id: p for p in [Place("p1", "Near", "park", 0, 0),
                                  Place("p2", "Far", "park", 0, 1)]}
        intent = TripIntent("Test city", date.today(), number_of_days=1, pace="busy",
                            must_do_place_ids=["p1", "p2"])
        with self.assertRaisesRegex(ValueError, "must-do"):
            create_initial_trip(intent, TasteProfile(), places, (0, 0))

    def test_ai_assignments_must_leave_walking_time(self):
        trip = self.make_trip("11:30")
        places = {p.id: p for p in [Place("p1", "Near", "park", 0, 0),
                                  Place("p2", "Second", "museum", 0, .01),
                                  Place("far", "Far", "museum", 0, .1)]}
        self.assertEqual(schedule_errors(trip), [])
        with self.assertRaisesRegex(ValueError, "Invalid initial schedule"):
            apply_initial_assignments(trip, places, [{"activity_id": "a1", "place_id": "p1"},
                                                     {"activity_id": "a2", "place_id": "far"}])


if __name__ == "__main__":
    unittest.main()
